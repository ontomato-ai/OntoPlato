# Install OntoPlato

Follow this page to deploy a new instance from an installation package, sign in for the first time, and create the first business domain.

## Before you install

First confirm the target server's CPU architecture (`amd64` or `arm64`) and image registry reachability. The host must have **Docker 26+** (with the Docker Compose v2 plugin) and **Python 3.8+** installed in advance.

<!-- Draft: public Compose-based installation instructions are being updated by the documentation workstream; see deploy/README.md for the current Compose templates. -->

<a name="run-the-installer"></a>

## Run a fresh installation

Extract the installation package, enter the extracted directory, and run the interactive installer:

```bash
tar -xf <package-file-name>.tar
cd <extracted-directory>
sudo ./install.sh
```

Follow the terminal prompts to fill in the two core inputs; press Enter for the remaining options to accept the defaults:

1. **Browser access address (`--public-host`)**: the IP address or domain name that browsers actually use to reach this server.
2. **Initial super administrator password**: on a fresh installation, the script asks you to set a sign-in password for `superAdmin` and writes it in plaintext to `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` in the `.env` file, which has `0600` permissions.

Notes:

- **You do not need to edit `.env.example` in advance**: the installer generates the database password, internal service secrets, sign-in token signing key, and password salt automatically.
- **Rerunning after a failure restores your inputs**: if the installation fails midway, resolve the environment or network issue as prompted and rerun the same command; the script remembers the choices from the unfinished run. To deploy a second, independent instance on the same machine, use a new deployment directory and a different `--project` name.

### Non-interactive installation

If you prefer not to answer prompts one by one, add `-y` and pass the values through options and environment variables:

```bash
sudo ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD='<initial-password>' ./install.sh -y --public-host <access-IP-or-domain>
```

- Every `--parameter` shown in an interactive question means exactly the same as the matching command-line option. Run `./install.sh --help` to see common options such as `--deploy-dir`, `--frontend-port`, `--project`, and `--version`.
- A fresh non-interactive installation (`-y`) **must** receive `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` through an environment variable in advance. If it is missing, the installation stops with an error instead of waiting for input.
- When rerunning or updating a database that already has a `superAdmin` account, the installer does not read or overwrite the existing super administrator password. See [Configure the initial super administrator](configuration.md#configure-the-initial-super-administrator) for details.

If the services fail to start, go to the deployment directory and run `sudo docker compose ps` and `sudo docker compose logs --tail 100` to inspect container status and logs, fix the cause, and rerun the installation command. See [Operations](operations.md) for more troubleshooting entry points.

<a name="sign-in-as-the-initial-super-administrator"></a>

## First sign-in and the super administrator's permission boundary

After installation completes, open the access address printed at the end of the script and sign in with the account `superAdmin` and the initial password you just set.

- **The super administrator has no business domain**: after signing in, `superAdmin` enters only the **Super Admin Console**, where it can manage business domains, manage global accounts, set tab appearance, and check the running version under **System monitoring**. To configure models, connect data sources, build ontologies, or query business data, sign in with a domain administrator or domain member account that has the corresponding permissions.
- **Change the initial password promptly**: open **Change My Password** in the top-right corner of the page. After changing it, sign in with the new password. `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD` in `.env` takes effect only when `superAdmin` is first created in an empty database; rerunning or updating an existing deployment keeps the account and credentials already in the database. See [Configure the initial super administrator](configuration.md#configure-the-initial-super-administrator) for details.

<a name="create-a-domain"></a>

## Create the first business domain

1. As `superAdmin`, open **Super Admin Console → Domains** and click **Create Domain**.
2. Enter the domain name and domain administrator account. **The domain administrator login name must be unique across the entire platform.** If it duplicates any existing valid account in the platform, domain creation is rejected with the error `Admin account already exists!`.
3. Enter a non-empty password manually in **Domain Admin Password** and submit (the platform no longer sets a default password for domain administrators).
4. Sign out of the super administrator account, sign in with the domain administrator account and password you just created, and confirm that you can enter the new domain.

Once inside the domain, configure model providers and data source connections as described in [Configure a running domain](configuration.md#configure-a-running-domain), then run a read-only query to verify with the [Quickstart](../quickstart.md).

To automate domain creation with an Agent, explicitly pass `adminPassword` following the `domain-create` command convention in this repository's [Process Admin skill](../../../agent-skills/zh/ontomato-process-admin/SKILL.md).
