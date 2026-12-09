# Releasing PeeDeeF

## License obligations, in short

PeeDeeF is AGPL-3.0-or-later because it links PyMuPDF/MuPDF (AGPL). Every public
installer must come with:

- the source code of that exact version (the GitHub Release names the commit, and
  GitHub attaches the source archive for the tag automatically);
- LICENSE and the third-party notices. `_packaging/bundle_notices.py` runs inside the
  PyInstaller spec, copies the texts into `_internal/peedeef/licenses`, writes
  `BUNDLED_COMPONENTS.txt`, and **fails the build if a bundled package is not covered
  in `licenses/THIRD_PARTY_NOTICES.txt`**. When adding a runtime dependency, add it to
  the notices and to `COVERED` in that script, or exclude it in `peedeef.spec`;
- Qt as separate, replaceable DLLs (LGPL). The one-folder build does this; CI checks
  that `Qt6Core.dll` is a separate file. Do not switch to a one-file build.

## Making a release

1. Bump `__version__` in `peedeef/__init__.py` on `dev`, get CI green, merge `dev` into `main`.
2. Tag the merge commit on `main` and push the tag:
   `git tag v0.8.0 && git push origin v0.8.0`
3. The Release workflow checks the tag matches `__version__` and is on `main`, runs the
   tests, builds, signs (when set up), and creates a **draft** release with the
   installer and `SHA256SUMS.txt`.
4. Review the draft on the Releases page and press Publish. Nothing is public before that.

## Code signing setup (Azure Artifact Signing)

Signing in the Release workflow turns on by itself once the repository variable
`ARTIFACT_SIGNING_ACCOUNT` exists. Until then releases are built unsigned and the
release notes say so.

1. Create an Azure account with pay-as-you-go billing. The billing account must be of
   type **Individual**, and its legal name and address must match your government ID.
2. Azure portal > Subscriptions > your subscription > Resource providers: register
   **Microsoft.CodeSigning**.
3. Create an **Artifact Signing account** (Basic tier, region East US). Note the account
   name. East US's endpoint is `https://eus.codesigning.azure.net/`.
4. On the account, give yourself the **Artifact Signing Identity Verifier** role
   (Access control (IAM)). Then Identity validations > New identity > Public, choose
   individual, enter your details exactly as on your ID, and finish the emailed
   verification steps. Microsoft says this takes 1 to 30 business days.
5. When validation shows Completed: Certificate profiles > Create > **Public Trust**,
   pick the validation, and note the profile name.
6. Microsoft Entra ID > App registrations > New registration (for example
   "peedeef-github-signing"). Under Certificates & secrets create a client secret and
   copy its value. Note the Application (client) ID and Directory (tenant) ID.
7. On the Artifact Signing account > Access control (IAM), give that app the
   **Artifact Signing Certificate Profile Signer** role.
8. GitHub > skyjoe66/peedeef > Settings > Secrets and variables > Actions:
   - Variables: `ARTIFACT_SIGNING_ENDPOINT`, `ARTIFACT_SIGNING_ACCOUNT`, `ARTIFACT_SIGNING_PROFILE`
   - Secrets: `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`

The client secret expires (at most 24 months). Put a renewal reminder in your calendar;
an expired secret makes the signing step fail, and the release will not be drafted.

Signing does not remove the SmartScreen prompt on day one. Microsoft builds reputation
for the signing identity over consecutive signed releases and downloads; keep signing
every release with the same identity.

Sources: [Microsoft code signing options](https://learn.microsoft.com/windows/apps/package-and-deploy/code-signing-options),
[Artifact Signing quickstart](https://learn.microsoft.com/azure/artifact-signing/quickstart),
[artifact-signing-action](https://github.com/Azure/artifact-signing-action).
