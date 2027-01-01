# Local workspace

The repository deliberately separates public source code from private runtime data.

## Writable workspace

An editable checkout uses the ignored `.local/` directory by default:

```text
.local/
├── .env
└── data/
    ├── multiagent.db
    ├── runs/
    └── assets/
```

The entire directory is ignored by Git.

When a new version of the program has to update a database already in use, it
first saves a copy beside it, `multiagent.before-update-from-<version>.db`. If
the update fails, the database stays as it was. To go back to the earlier
version of the program, close it, move `multiagent.db` and any
`multiagent.db-wal` and `multiagent.db-shm` to another folder, and rename the
copy to `multiagent.db`. Each package with runs has its own database, in
`bundles/<name>/` inside the same folder, and its own copy: do the same there.
The copies hold the same private data. The program only replaces one when it
updates again from that same version, and never deletes the others.

A normal wheel installation defaults to `~/.multi-agent-framework/` instead.
Read-only catalog, workflow, prompt, skill, and migration files come from the
installed package. Neither mode writes runtime data to those resource files.

## What belongs there

- API keys and private configuration.
- Development or production SQLite databases.
- Runs and model responses.
- Private assets, logos, or customer material.
- Manual-test data.
- Backups and snapshots.
- Internal notes not intended for the public repository.

## Changing the location

Set `LOCAL_DIR` in `.local/.env` for an editable checkout, or in
`~/.multi-agent-framework/.env` for a wheel installation, to move the writable
workspace:

```dotenv
LOCAL_DIR=D:\multiagent-private
```

This allows the repository to be deleted or cloned again without losing local runtime data.

## Practical rule

If a file contains information that should never appear in a public commit, its safety should not depend on remembering to clean it before committing. Generate or store it directly inside `.local/` or the path configured through `LOCAL_DIR`.

## Built-in file tools

Workflow steps can list, read, write, and move UTF-8 `.md`, `.csv`, `.json`, and `.txt` files inside a single folder declared through `FILE_TOOLS_ROOT` (`Settings(file_tools_root=...)`) without Git. Write and move calls pause in `tool_approval` until a person approves them, and all paths are confined to that folder. See [Built-in file tools](FILE_TOOLS.md) for arguments, outputs, approvals, error codes, and workflow examples.
