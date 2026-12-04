# Releasing Prior

Two packages ship from this repository: the Python library and its HTTP server on PyPI, and the thin TypeScript client on npm. Both are published from a `v*` tag by GitHub Actions. Nothing here runs by hand.

## The two names

- **PyPI: `prior-sdk`.** The import package is still `prior`, so `import prior` and the `prior`, `prior-mcp` and `prior-checklist` commands are unchanged. The distribution is not called `prior` because PyPI already has an unrelated `prior` project (AI2's dataset loader, 1.x). This is the same call the npm side made: `prior-sdk` was free on 4 Dec 2026.
- **npm: `prior-sdk`.** Unclaimed on 4 Dec 2026. `prior` on npm is someone else's package.

## The two secrets

Both live in the repository under Settings → Secrets and variables → Actions. The workflows refuse to run without them and name the missing one in the error. Neither is committed anywhere.

| Secret | What it is | Who owns it |
|---|---|---|
| `PYPI_API_TOKEN` | A PyPI API token scoped to the `prior-sdk` project, from https://pypi.org/manage/account/token/ | Tobi |
| `NPM_TOKEN` | An npm automation token with write access to `prior-sdk`, from https://www.npmjs.com/settings/tokens | Tobi |

`npm publish` also asks npm for a provenance attestation, so the repository must be public for that attestation to verify.

## Order

1. **Green CI on main.** `gh run list --branch main --limit 5` shows the latest `CI` and `sdk` runs green on the commit you mean to release. A tag on a red commit publishes a broken package, and neither registry will let you take it back.
2. **Bump the version in both manifests.** The same string in `pyproject.toml` (`[project] version`) and `sdk/package.json`. Run `npm version 0.1.0 --no-git-tag-version` inside `sdk/`: it writes both `sdk/package.json` and the two version fields in `sdk/package-lock.json`, so the lockfile does not drift.
3. **Land the bump on main through a pull request** and wait for CI on the merged commit. The tag goes on the merge.
4. **Tag and push the tag:**
   ```bash
   git tag -a v0.1.0 -m "Prior 0.1.0"
   git push origin v0.1.0
   ```
   Both workflows compare the tag to the version in the manifest and stop if they disagree. `v0.1.0` on a 0.1.0 manifest is the only pairing that publishes.
5. **Watch both workflows.** `gh run list --limit 4` shows `publish pypi` and `publish npm`. They run in parallel and both must be green. If one is red the release is half-shipped: neither PyPI nor npm accepts a second upload of the same version, so the fix is a patch bump and a new tag, never a re-tag.
6. **Confirm the install lines resolve.** A tag being pushed only means the tarballs uploaded; it does not mean the registry is serving them:
   ```bash
   python -m venv /tmp/prior-release
   /tmp/prior-release/bin/pip install prior-sdk==0.1.0
   /tmp/prior-release/bin/python -c "import prior; print(prior.__file__)"
   npm view prior-sdk@0.1.0 version license dist.tarball
   ```
   The Python import must print a path inside `/tmp/prior-release`, not your checkout, and `pip show prior-sdk` must list `pydantic`, `fastapi` and `uvicorn`. The npm line must print `0.1.0`, `MIT` and a tarball URL.
7. **Update the docs' install lines.** Today they install from `git+https://github.com/tobi-techy/prior.git`. Once step 6 passes, they become `pip install prior-sdk` and `npm install prior-sdk`.

## Fail-closed behaviour

- No `PYPI_API_TOKEN` or no `NPM_TOKEN`: the run stops in its first step with an `::error::` naming the secret and its owner. Nothing is published anonymously, and no upload is attempted.
- Tag and version disagree: both workflows stop before building.
- `npm publish` runs only after `npm ci`, `npm run build` and `npm test` pass, and `python -m build` runs only after the Python tree builds a wheel and a sdist.

## Licences

MIT, in `LICENSE` at the root, `license` in `pyproject.toml`, and `sdk/LICENSE` for the npm tarball: npm only packs a licence that sits inside the package directory, so `sdk/LICENSE` is a copy and both files move together when the licence changes.
