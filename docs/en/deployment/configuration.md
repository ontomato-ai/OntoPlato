# Configure OntoPlato

Read this page to change the deployment's access address, manage the initial super administrator and authentication secrets, or configure model and data source connections for a business domain.

## Deployment configuration (`.env`)

All deployment parameters for the instance are stored in the `.env` file in the deployment directory. For the purpose and default of every setting, see the [configuration example](../../../deploy/.env.example).

- A fresh installation does not need a pre-copied `.env.example`: the installer writes the required site configuration automatically and generates the database password and internal service secrets.
- To enable advanced or optional features, find the matching entry in `.env.example`, copy it into the actual `.env`, uncomment it and set a value, then restart the corresponding containers as the services require.
- When updating an existing deployment, **do not overwrite the site's `.env` with the new template**. Add or change only the entries that changed for that version, and keep the existing configuration, secrets, and data directories. See [Update and upgrade](operations.md#upgrade).

<a name="back-up-authentication-secrets"></a>

## Safeguard and back up authentication secrets

The following two settings directly affect account sign-in and API key validation. Always keep the distinction clear during routine operations and migration:

- **`ONTOMATO_AUTH_SALT` (shared salt for passwords and API keys)**: generated randomly on a fresh installation. Storage and verification of account passwords and issued API keys all depend on this salt. If you replace the salt, or lose the `.env` containing the original salt without a backup, all existing passwords and API keys stop working. Therefore **the database and `.env` must be backed up and restored together**; when restoring the database to another freshly installed instance, you must bring the original salt with it.
- **`SA_TOKEN_JWT_SECRET` (sign-in token signing key)**: generated randomly on a fresh installation and used to issue and verify sign-in tokens. If you change or rotate this key, previously issued sign-in tokens become invalid and users simply sign in again; existing passwords and API keys are unaffected.

<a name="configure-the-initial-super-administrator"></a>

## Configure the initial super administrator

- **Fresh interactive installation**: when the deployment directory has no `.env` yet, the installer prompts for the initial super administrator password and writes it in plaintext to the `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` entry in `.env`, which has `0600` permissions. Treat `.env` as a sensitive secret file: do not commit it to a code repository or forward it casually.
- **Fresh non-interactive installation (`-y`)**: you must pass `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` to the installer through an environment variable in advance; if it is missing, the installation stops. For the exact command and how to pass values, see [Run a fresh installation](install.md#run-the-installer).
- **When it takes effect**: this variable is used only when `superAdmin` is initialized for the first time in an empty database. Once a `superAdmin` exists in the database, the service starts with the credentials already in the database; rerunning the installer, updating the deployment, or editing this value in `.env` afterward does not reset the existing super administrator's password.

The domain administrator password is not configured in `.env`; the person creating the domain sets it separately when [creating the first business domain](install.md#create-a-domain).

<a name="configure-a-running-domain"></a>

## Configure a running domain

`superAdmin` does not enter business domains. Sign in with the target domain's domain administrator account to complete the following:

1. **Configure models**: open **System settings → Models → Providers & models**, add model providers and the required chat and embedding models, then set the default model for each scenario under **Model usage**.
2. **Check business data sources**: open **System settings → Connections → Data adapters** to configure or test business data source connectivity.

Once models and data connections are ready, continue with modeling, mappings, and verification per [Model and data](../capabilities/model-and-data.md#connect-and-verify).
