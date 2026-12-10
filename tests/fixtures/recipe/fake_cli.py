"""A fake agent command line for the recipe tests (EXA-T21a). It never starts another program.

Called by a launcher the test writes: ``python fake_cli.py <spec.json> <the recipe arguments...>``. It records what it
received (its arguments, its folder, its standard input and the prompt files in its folder) as one JSON line in the log
the spec names, then prints what the spec says and exits with the spec's code.

Spec keys: ``log`` (required), ``stdout``, ``stderr``, ``exit_code``, ``echo_stdin`` (write the standard input back to
stdout and stderr) and ``echo_prompt_file`` (the same with the prompt files of the folder).
"""
import json
import os
import sys


def main() -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    spec_path, args = sys.argv[1], sys.argv[2:]
    with open(spec_path, encoding="utf-8") as handle:
        spec = json.load(handle)
    stdin_text = sys.stdin.read()
    prompt_files = {}
    for name in sorted(os.listdir(".")):
        if name.startswith("maf-prompt-") and name.endswith(".md"):
            with open(name, encoding="utf-8") as handle:
                prompt_files[name] = handle.read()
    record = {"argv": args, "cwd": os.getcwd(), "stdin": stdin_text, "prompt_files": prompt_files}
    with open(spec["log"], "a", encoding="utf-8") as log:
        log.write(json.dumps(record) + "\n")
    if spec.get("echo_stdin"):
        sys.stdout.write(stdin_text)
        sys.stderr.write(stdin_text)
    if spec.get("echo_prompt_file"):
        for text in prompt_files.values():
            sys.stdout.write(text)
            sys.stderr.write(text)
    sys.stdout.write(spec.get("stdout", ""))
    sys.stderr.write(spec.get("stderr", ""))
    sys.stdout.flush()
    sys.stderr.flush()
    return int(spec.get("exit_code", 0))


if __name__ == "__main__":
    sys.exit(main())
