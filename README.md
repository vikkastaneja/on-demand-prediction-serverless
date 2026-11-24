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

Terraform provisions the shared AWS infrastructure. The commands below assume Windows PowerShell; the current Lambda packaging paths are Windows-specific.

Prerequisites:

- Python 3.11, Terraform 1.10 or later, and AWS CLI
- AWS credentials with permissions to create and use the resources
- An AWS account with no conflicting resources using the fixed names in `terraform/`
- A separate, private S3 state bucket; see [DAY2_REPRODUCTION.md](./DAY2_REPRODUCTION.md#remote-state-setup-and-migration)

From the repository root:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Confirm the AWS account, set the state bucket name, initialize Terraform, and review the plan:

```powershell
$account = aws sts get-caller-identity --query Account --output text
if ($LASTEXITCODE -ne 0 -or $account -notmatch '^\d{12}$') {
  throw "Could not determine the AWS account."
}
$account
$stateBucket = "einstein-lite-tfstate-$account-usw2"
```

Confirm that the displayed account is the intended one before initializing:

```powershell
terraform -chdir=terraform init -backend-config="bucket=$stateBucket"
terraform -chdir=terraform validate
terraform -chdir=terraform plan
```

The naming convention selects the state bucket; it does not create it. For an existing local-state deployment, follow the migration instructions rather than running a fresh initialization blindly.

If the plan is correct for your account, apply it and review the new plan before confirming:

```powershell
terraform -chdir=terraform apply
```

Resources use `us-west-2`. Provisioning and tests may incur AWS charges. The S3 backend is configured with encryption and lock files. State and local backups may contain sensitive information and must not be committed or shared. Access to the state bucket must be restricted with appropriate AWS permissions.

Set the API URL and bucket from the Terraform outputs:

```powershell
$env:EINSTEIN_API_URL = terraform -chdir=terraform output -raw api_url
$env:EINSTEIN_TRAINING_BUCKET = terraform -chdir=terraform output -raw training_bucket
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
- `terraform/` — Terraform configuration for the shared infrastructure
- `PROGRESS.md` — deployment status, operational details, and recovery guidance
- `DAY2_REPRODUCTION.md` — Terraform rebuild and validation walkthrough

## Cleanup limitations

Offboarding removes tenant training objects, model objects, and model registry rows. It does not purge logs, queue messages, backups, or warm Lambda caches. Versioned S3 buckets are not supported by the delete worker.

`terraform destroy` can permanently delete tables, tombstones, and queue messages. The application bucket has `force_destroy = false`, so a nonempty bucket must be handled separately. Lambda-created CloudWatch log groups and the separately created state bucket are not managed by this Terraform configuration and may remain after destroy. Review data retention and costs before cleanup.