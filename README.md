# Einstein Lite

A serverless, multi-tenant prototype for training and serving simple linear-regression models on AWS.

## How it works

1. **Onboard:** create an approved tenant.
2. **Train:** submit data; SQS triggers a trainer Lambda that stores a model in S3.
3. **Register:** an S3 event triggers model registration in DynamoDB.
4. **Predict:** retrieve a prediction from the latest registered model.
5. **Offboard:** revoke the tenant and asynchronously delete its training data and models.

The tenant record remains as a `DELETED` tombstone. Failed or uncertain work requires manual investigation.

## API

| Method | Route | Purpose |
|---|---|---|
| `POST` | `/tenants` | Onboard a tenant |
| `POST` | `/train` | Submit training data |
| `GET` | `/predict?tenant_id=...&x=...` | Request a prediction |
| `DELETE` | `/tenants/{tenant_id}` | Revoke and queue cleanup |

Requests must be signed with AWS SigV4 using IAM credentials authorized to invoke the API.

**Security limitation:** IAM authenticates callers, but this prototype does not enforce per-tenant authorization.

## Setup

This repository currently requires an existing deployment. Terraform provisioning is not yet implemented.

Prerequisites:

- Python 3.11
- AWS credentials and permissions for the deployed resources
- An API and resources configured in `us-west-2`

From the repository root in PowerShell:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Set the deployed API URL and bucket:

```powershell
$env:EINSTEIN_API_URL = 'https://YOUR-API-ID.execute-api.us-west-2.amazonaws.com'
$env:EINSTEIN_TRAINING_BUCKET = 'YOUR-BUCKET-NAME'
```

The test scripts currently expect DynamoDB tables named `tenants` and `models`.

## Try a prediction

For an existing ACTIVE tenant with a model:

```powershell
python .\scripts\api-request-test.py YOUR-TENANT-ID 5
```

## Run tests

Local unit tests:

```powershell
python -m unittest discover -s tests -v
```

AWS end-to-end test:

```powershell
python .\scripts\e2e.py
```

The end-to-end test creates a synthetic tenant, trains and deletes its data, and retains its tombstone. It requires API, S3, and DynamoDB permissions and may incur AWS charges. If it fails, inspect the printed tenant ID before rerunning.

The DLQ drill is in `scripts/e2e-dlq-test.py`. It intentionally creates failed work and modifies a shared queue during recovery; review its safeguards and use it only in a controlled environment.

## Repository layout

- `src/` — Lambda handlers and work tracking
- `scripts/` — deployment helpers, tests, and recovery tools
- `tests/` — local unit tests
- `terraform/` — reserved for the planned Terraform rebuild
- `PROGRESS.md` — deployment status, operational details, and recovery guidance

## Cleanup limitations

Offboarding removes tenant training objects, model objects, and model registry rows. It does not purge logs, queue messages, backups, or warm Lambda caches. Versioned S3 buckets are not supported by the delete worker.