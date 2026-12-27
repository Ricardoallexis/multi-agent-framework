# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Draft an office from plain language, then build a fixed data-only package for the existing office card."""
from __future__ import annotations

import io
import json
import re
import unicodedata
import zipfile
from collections.abc import Mapping
from typing import Any

import yaml
from pydantic import ValidationError

from ..contracts import ModelTier, OfficeDraftProposal
from ..document_trust import FIXED_CLAUSE, Provenance, wrap_untrusted
from .errors import INVALID_REQUEST, ServiceError, service_errors
from .new_session import TEXT_MAX, _BudgetCut, _Refused, _SecretReview
from .project_draft import _text

CORRECTION_MAX = 1000
LOCAL_MODELS_MAX = 5
REQUEST_PROVENANCE = Provenance(kind="gui_free_text", label="office request typed in the new office chat")
PREVIOUS_PROVENANCE = Provenance(kind="model_output", label="previous office draft")
CORRECTION_PROVENANCE = Provenance(kind="gui_free_text", label="correction typed in the new office chat")
RESERVED_IDS = frozenset({"draft", "example", "stage"})   # fixed parts of the /offices routes
# The few fixed words a person reads in the office, in the language of the GUI; the ids stay the same in both.
WORDS = {
    "en": {"coordination": "Coordination", "drafter": "AI writer", "reviewer": "Reviewer",
           "review": "Review the draft before it is used.", "request": "Request", "example": "Describe what you need.",
           "sample_title": "Example draft", "sample_content": "Example text for review.",
           "ask": "Ask for", "prepare": "Prepare",
           "answer": "Return a JSON object with `title` and `content` for the person to review."},
    "es": {"coordination": "Coordinación", "drafter": "IA que redacta", "reviewer": "Persona que revisa",
           "review": "Revisa el borrador antes de usarlo.", "request": "Encargo", "example": "Describe lo que necesitas.",
           "sample_title": "Borrador de ejemplo", "sample_content": "Texto de ejemplo para revisar.",
           "ask": "Pide", "prepare": "Prepara",
           "answer": "Devuelve un objeto JSON con `title` y `content` para que la persona lo revise."},
}
INSTRUCTIONS = (
    "Help a person describe an office. Reply with one JSON object and nothing else: "
    '{"name":"<office name>","description":"<what it does>","areas":['
    '{"name":"<area name>","purpose":"<what it does>","asks":"<what the person asks it>",'
    '"delivers":"<what it gives for review>","rules":["<plain language rule>"],"sensitive":false}]}. '
    "Give 1 to 8 areas and up to 6 rules per area. Write in the language of the request. "
    "Only propose text and the sensitive yes/no flag. Give no ids, paths, permissions, models, apps, tools or code. "
    "Mark an area sensitive if its work could contain private information. A correction revises the whole previous "
    "draft without dropping unaffected details. The server builds the files, and a person must approve installation."
)


def _invalid(message: str, path: str = "draft") -> ServiceError:
    return ServiceError(INVALID_REQUEST, message, status=422, details={"field": "draft", "path": path})


def clean_draft(draft: Any) -> dict[str, Any]:
    """Accept only the text-only contract and trim every text before using it."""
    if isinstance(draft, OfficeDraftProposal):
        draft = draft.model_dump()
    if not isinstance(draft, Mapping):
        raise _invalid("The office draft must be an object")
    try:
        proposal = OfficeDraftProposal.model_validate(dict(draft))
    except ValidationError as error:
        first = error.errors()[0]
        path = ".".join(str(part) for part in first["loc"])
        raise _invalid(f"The office draft does not have the expected structure ({path}: {first['msg']})", path) from None
    result: dict[str, Any] = {"name": proposal.name.strip(), "description": proposal.description.strip(), "areas": []}
    for field in ("name", "description"):
        if not result[field]:
            raise _invalid(f"The office needs a {field}", field)
    for number, area in enumerate(proposal.areas):
        item = {"name": area.name.strip(), "purpose": area.purpose.strip(), "asks": area.asks.strip(),
                "delivers": area.delivers.strip(), "rules": [rule.strip() for rule in area.rules],
                "sensitive": area.sensitive}
        for field in ("name", "purpose", "asks", "delivers"):
            if not item[field]:
                raise _invalid(f"Area {number + 1} needs a {field}", f"areas.{number}.{field}")
        for rule_number, rule in enumerate(item["rules"]):
            if not rule or len(rule) > 400:
                raise _invalid("An area rule must contain 1 to 400 characters",
                               f"areas.{number}.rules.{rule_number}")
        result["areas"].append(item)
    return result


def _slug(value: str, fallback: str, maximum: int = 32) -> str:
    ascii_name = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:maximum].rstrip("-")
    return slug or fallback


def _unique(base: str, taken: set[str], *, maximum: int = 40) -> str:
    candidate = base[:maximum].rstrip("-")
    number = 2
    while candidate in taken:
        suffix = f"-{number}"
        candidate = base[:maximum - len(suffix)].rstrip("-") + suffix
        number += 1
    taken.add(candidate)
    return candidate


def _keep_sensitive(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> None:
    """A correction never lowers a private area. Areas pair by name (the nth of a repeated name with the nth). When a private
    area is no longer there by name it may have been renamed and moved, so every area with a new name becomes private."""
    def keys(areas: list[dict[str, Any]]) -> list[tuple[str, int]]:
        seen: dict[str, int] = {}
        found = []
        for area in areas:
            name = area["name"].casefold()
            seen[name] = seen.get(name, 0) + 1
            found.append((name, seen[name]))
        return found

    old, new = keys(before), keys(after)
    lost = any(area["sensitive"] and key not in new for key, area in zip(old, before))
    for key, area in zip(new, after):
        area["sensitive"] = area["sensitive"] or (before[old.index(key)]["sensitive"] if key in old else lost)


def _yaml(document: dict[str, Any]) -> bytes:
    return yaml.safe_dump(document, allow_unicode=True, sort_keys=False, width=1000).encode("utf-8")


def _literal(text: str) -> str:
    """Keep model text literal when the prompt template formats its one {request} input."""
    return text.replace("{", "{{").replace("}", "}}")


class OfficeDraftServices:
    def __init__(self, services: Any) -> None:
        self._services = services

    @staticmethod
    def build_prompt(text: str, *, previous: Mapping[str, Any] | None = None, correction: str = "") -> str:
        parts = [INSTRUCTIONS, FIXED_CLAUSE, "OFFICE_REQUEST:", wrap_untrusted(text, REQUEST_PROVENANCE)]
        if previous is not None and correction:
            parts += ["PREVIOUS_DRAFT_JSON:",
                      wrap_untrusted(json.dumps(previous, ensure_ascii=False, separators=(",", ":")), PREVIOUS_PROVENANCE),
                      "CORRECTION:", wrap_untrusted(correction, CORRECTION_PROVENANCE)]
        return "\n\n".join(parts)

    def _local_models(self) -> list[str]:
        current = self._services.settings.gui_new_session_model
        models = self._services.system.catalog.models
        found = [model_id for model_id, spec in models.items()
                 if model_id != current and str(spec.tier).casefold() == ModelTier.LOCAL.value]
        return sorted(found)[:LOCAL_MODELS_MAX]

    @staticmethod
    def _held(reason: str, **extra: Any) -> dict[str, Any]:
        return {"reason": reason, "draft": None, **extra}

    @service_errors
    def draft(self, text: str, *, previous: Any = None, correction: str | None = None,
              confirm_cloud: bool = False, approval_id: str | None = None,
              cloud_model: str | None = None) -> dict[str, Any]:
        request = _text("text", text, TEXT_MAX)
        fix = _text("correction", correction, CORRECTION_MAX, required=False)
        before = clean_draft(previous) if previous is not None else None
        if fix and before is None:
            raise _invalid("A correction needs the previous draft", "previous")
        owner = self._services.new_session
        settings = self._services.settings
        base = {"model": settings.gui_new_session_model}
        if not owner.enabled:
            return self._held("disabled", **base)
        tier = owner._model_tier()
        base["tier"] = tier.value
        if confirm_cloud and cloud_model is not None and cloud_model != settings.gui_new_session_model:
            confirm_cloud = False
        if tier != ModelTier.LOCAL and not confirm_cloud:
            return self._held("cloud_confirmation_required", **base, local_models=self._local_models())
        try:
            asked = owner._ask(self.build_prompt(request, previous=before, correction=fix),
                               approval_id=approval_id, output_schema=OfficeDraftProposal)
        except _SecretReview as held:
            return self._held("secret_review_required", **base, approval_id=held.approval_id)
        except _BudgetCut:
            return self._held("budget_cut", **base)
        except _Refused:
            return self._held("refused", **base)
        except Exception as exc:  # noqa: BLE001 - provider and structured-output failures become reasons
            from ..errors import QuotaExceeded, RateLimitExceeded, StructuredOutputError
            from .limits import limit_notice
            if isinstance(exc, (QuotaExceeded, RateLimitExceeded)):
                return self._held("limit_reached", **base,
                                  limit=limit_notice(self._services, settings.gui_new_session_model, retry_at=exc.retry_at))
            return self._held("invalid_output" if isinstance(exc, (StructuredOutputError, ValidationError))
                              else "model_error", **base)
        try:
            checked = clean_draft(asked)
        except ServiceError:
            return self._held("invalid_output", **base)
        if before is not None:
            _keep_sensitive(before["areas"], checked["areas"])
        return {"reason": "", "draft": checked, **base}

    def package_bytes(self, draft: Any, *, language: str = "en") -> bytes:
        """Build a byte-stable, code-free office package from a freshly checked proposal."""
        clean = clean_draft(draft)
        words = WORDS.get(language, WORDS["en"])
        occupied = {item["id"] for item in self._services.offices.list()} | RESERVED_IDS
        office_id = _unique(_slug(clean["name"], "office"), occupied)
        area_ids: set[str] = set()
        areas = []
        files: dict[str, bytes] = {}
        for number, area in enumerate(clean["areas"], start=1):
            area_id = _unique(_slug(area["name"], f"area-{number}"), area_ids)
            root = f"areas/{area_id}"
            contract_name = "Draft"
            agent_id = "writer"
            workflow_id = "draft"
            areas.append({"id": area_id, "name": area["name"], "path": root,
                          "sensitivity": "sensitive" if area["sensitive"] else "normal",
                          "local_only": False, "requires": ["model.text"]})
            team = {"schema_version": 1, "id": f"{office_id}_{area_id}_team",
                    "description": area["purpose"],
                    "roles": [
                        {"id": "drafting", "purpose": area["purpose"], "rules": area["rules"],
                         "skills": [], "contracts": [contract_name], "capabilities": ["model.text"],
                         "permissions": []},
                        {"id": "review", "purpose": words["review"], "rules": [],
                         "skills": [], "contracts": [contract_name], "capabilities": ["doc.review"],
                         "permissions": []}],
                    "members": [{"id": "drafter", "kind": "agent", "agent": agent_id, "name": words["drafter"]},
                                {"id": "reviewer", "kind": "person", "name": words["reviewer"]}],
                    "assignments": [{"role": "drafting", "member": "drafter"},
                                    {"role": "review", "member": "reviewer"}],
                    "relationships": [{"type": "reviews", "from": "review", "to": "drafting"}]}
            contracts = {"schema": "maf.contracts/1", "contracts": {contract_name: {
                "description": area["delivers"], "fields": {
                    "title": {"type": "string", "max_length": 120},
                    "content": {"type": "string", "document": True}}}},
                "samples": {contract_name: {"title": words["sample_title"], "content": words["sample_content"]}}}
            catalog = {"agents": {agent_id: {"role": area["purpose"], "active": True,
                                              "capabilities": ["model.text"]}}}
            workflow = {"id": workflow_id, "description": area["purpose"], "max_iterations": 1,
                        "inputs": [{"name": "request", "label": words["request"], "description": area["asks"],
                                    "example": words["example"], "required": True, "type": "long_text"}],
                        "steps": [{"id": "write_draft", "description": area["delivers"], "agent": agent_id,
                                   "prompt_id": f"{area_id}/{workflow_id}", "prompt_version": 1, "skills": [],
                                   "contract": contract_name, "preferred_model": "local_default",
                                   "fallback_model": None, "requires_web": False, "when": None,
                                   "checkpoint_after": True}]}
            prompt = (f"{_literal(area['purpose'])}\n"
                      + "\n".join(_literal(rule) for rule in area["rules"])
                      + f"\n{words['ask']}: {_literal(area['asks'])}\n{words['prepare']}: {_literal(area['delivers'])}\n"
                      + f"{words['request']}:\n{{request}}\n"
                      + words["answer"] + "\n")
            files[f"{root}/team.yaml"] = _yaml(team)
            files[f"{root}/contracts.yaml"] = _yaml(contracts)
            files[f"{root}/catalog/agents.yaml"] = _yaml(catalog)
            files[f"{root}/prompts/{area_id}/{workflow_id}.v1.md"] = prompt.encode("utf-8")
            files[f"{root}/workflows/{workflow_id}.yaml"] = _yaml(workflow)
        office = {"schema": "maf.office/1", "id": office_id, "name": clean["name"],
                  "description": clean["description"], "local_only": False,
                  "orchestrator": {"enabled": True, "name": words["coordination"],
                                   "default_plan": [{"area": areas[0]["id"], "workflow": "draft"}]},
                  "areas": areas, "relations": []}
        files["office.yaml"] = _yaml(office)
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(files):
                info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o600 << 16
                archive.writestr(info, files[path])
        return output.getvalue()

    @service_errors
    def stage(self, draft: Any, *, language: str = "en") -> dict[str, Any]:
        """Only prepare the existing installation card; installation still needs its approval."""
        return self._services.offices.stage_zip(self.package_bytes(draft, language=language), filename="office-draft.zip")
