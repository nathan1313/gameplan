## 1. Issue struct

- [x] 1.1 Issue { number, title, repo, labels, age } (Serialize/Deserialize).

## 2. list_open_issues

- [x] 2.1 list_open_issues() command.
- [x] 2.2 Reads configured repos.
- [x] 2.3 Falls back to gh CLI subprocess.

## 3. Tests

- [x] 3.1 Issue struct serializes correctly.
- [x] 3.2 list_open_issues handles gh CLI failure (returns []).

## 4. Validation

- [x] 4.1 cargo test passes.
- [x] 4.2 openspec validate.
