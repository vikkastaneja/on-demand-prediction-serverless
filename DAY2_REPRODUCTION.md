# Day 2: Terraform rebuild and validation

This records the Windows PowerShell commands, files, results, and remaining
work for the Day 2 rebuild. Run commands from the `einstein-lite` project root.
The [Day 1 guide](./DAY1_REPRODUCTION.md) records the previous manual build.

## Safety and scope

- The original manual stack was deleted before this rebuild. The Terraform
  application stack described here was created, tested, and then destroyed.
  The separate state bucket remains.
- `plan` and `apply` use the currently selected AWS identity and Terraform
  state. Confirm the account and region and review every plan. Do not apply
  into an account with conflicting table, queue, role, or function names.
- Applying, running the AWS tests, and leaving resources running can incur
  charges. The tests create real synthetic tenants and retain tombstones.
- Terraform state is potentially sensitive. The S3 backend is initialized
  and contains the state for this deployment. Keep state and backups
  private; do not commit them, credentials, the generated ZIP, or the
  `.terraform` directory. The provider lock file is separate from state.
- The Lambda source paths in `terraform\lambdas.tf` use Windows separators;
  this walkthrough assumes Windows PowerShell.
- The Terraform API is IAM-authenticated but does **not** enforce per-tenant
  authorization. Offboarding has the same recovery and erasure limitations
  as Day 1.

## Prerequisites

Install AWS CLI, Terraform 1.10 or later, and Python 3.11. Configure an identity authorized
to provision the resources and perform the tests. In the original account,
the user had administrator permissions; use permissions appropriate for
your own environment.

```powershell
aws sts get-caller-identity
aws configure get region
terraform --version
python --version
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

The configuration and test scripts use `us-west-2`; the scripts also expect
the `tenants` and `models` tables. The DLQ drill includes an account-ID check
that must be reviewed before running in another account.

## Files and configuration

| File | Purpose |
|---|---|
| [versions.tf](./terraform/versions.tf) | AWS and archive providers and S3 backend; `us-west-2` |
| [main.tf](./terraform/main.tf) | Bucket, public-access block, and two on-demand DynamoDB tables |
| [queues.tf](./terraform/queues.tf) | Training and deletion queues and their DLQs |
| [iam.tf](./terraform/iam.tf) | Seven Lambda roles, logging attachments, and inline resource policies |
| [lambdas.tf](./terraform/lambdas.tf) | ZIP packaging, seven functions, and two SQS event-source mappings |
| [s3_events.tf](./terraform/s3_events.tf) | Scoped S3 invoke permission and model-created notification |
| [api.tf](./terraform/api.tf) | HTTP API, IAM-protected routes, Lambda permissions, and outputs |
| [e2e.py](./scripts/e2e.py) | Signed end-to-end lifecycle test |
| [e2e-dlq-test.py](./scripts/e2e-dlq-test.py) | Controlled DLQ failure and recovery drill |
| [reconcile_deletions.py](./scripts/reconcile_deletions.py) | Inspect or requeue pending deletion after manual review |

The checked provider lock file selected AWS provider `6.74.0` and archive
provider `2.8.1` during this build. The configuration permits AWS `>= 5.0,
< 7.0` and archive `~> 2.0`; later initialization may select different
versions if the lock file changes.

## Step 17: original initialization

The following commands were run before the S3 backend was added:

```powershell
terraform -chdir=terraform init
terraform -chdir=terraform fmt
terraform -chdir=terraform validate
```

The initial configuration contained the AWS provider. The archive provider
was added later and `init` was run again. Initializing a directory with no
configuration is not proof that the required providers were installed. With
the current backend configuration, a new initialization must supply the
state bucket as described below.

## Step 18: bucket, tables, and queues

The user added the infrastructure in three increments, reviewed each plan,
and applied it:

| Increment | Observed plan |
|---|---|
| Bucket and public-access block | 2 to add |
| DynamoDB tables | 2 to add |
| Training/deletion queues and DLQs | 4 to add |

```powershell
terraform -chdir=terraform fmt
terraform -chdir=terraform validate
terraform -chdir=terraform plan
terraform -chdir=terraform apply
```

Review the refreshed apply plan before entering `yes`. The bucket uses a
generated `einstein-lite-` prefix and blocks public access. It does not enable
versioning; the delete worker rejects buckets with enabled or suspended
versioning.

The tables are `tenants` (`tenant_id`) and `models` (`tenant_id`, `version`),
with string keys and on-demand billing. Queue settings:

| Main queue | Visibility timeout | DLQ | Max receive count |
|---|---:|---|---:|
| `training-jobs` | 360 seconds | `training-jobs-dlq` | 3 |
| `tenant-deletions` | 300 seconds | `tenant-deletions-dlq` | 3 |

## Step 19: execution roles and policies

The user created seven `einstein-*` roles and seven
`AWSLambdaBasicExecutionRole` attachments in a 14-resource plan. The seven
inline policies were then applied in batches of 2, 2, 2, and 1.

The policies reference Terraform-managed table, queue, and bucket ARNs rather
than the old account-specific values in the manual policy JSON files. The
delete-worker policy limits list and delete access to `raw/*` and `models/*`;
registration has a transactional tenant-status check. The managed logging
policy permits writing CloudWatch logs.

## Steps 20-21: Lambdas and event sources

Historically, after adding the archive provider and before adding the S3
backend, the user ran:

```powershell
terraform -chdir=terraform init
terraform -chdir=terraform fmt
terraform -chdir=terraform validate
terraform -chdir=terraform plan
python -m zipfile -l .\terraform\lambda-bundle.zip
```

The plan generated a local ZIP containing the Python modules under `src/`.
Terraform then created seven Python 3.11 functions in one 7-resource apply.
All used 128 MB; delete worker timeout was 50 seconds and the other functions
used 15 seconds. The common ZIP and `src.<module>.lambda_handler` handlers
include `src.work_tracking`.

Two further applies created:

1. Two enabled SQS event-source mappings, batch size 1: training to trainer,
   deletion to delete worker. Enabling them can process existing queued work.
2. S3 invoke permission plus an object-created notification for `models/`
   keys ending in `.json`, targeting register. Terraform manages the
   bucket's whole notification configuration.

## Step 22: HTTP API and lifecycle test

The API apply plan added 14 resources: the HTTP API, four integrations, four
IAM-authorized routes, four scoped Lambda invoke permissions, and an
auto-deployed `$default` stage. It also exposed `api_url` and
`training_bucket` outputs.

The original Day 2 output was:

```text
api_url = https://n7hfpwbte3.execute-api.us-west-2.amazonaws.com
training_bucket = einstein-lite-4d10f49fab617b90eb9945092c
```

These are historical identifiers; use outputs from your own deployment:

```powershell
$env:EINSTEIN_API_URL = terraform -chdir=terraform output -raw api_url
$env:EINSTEIN_TRAINING_BUCKET = terraform -chdir=terraform output -raw training_bucket
python .\scripts\e2e.py
```

Recorded result:

```text
Test tenant: e2e-999cefc8614346938f9409e2c053d78c
Training and prediction passed
Deletion passed; the test tombstone is retained
```

The test creates data and a tenant, verifies training/prediction and rejected
requests after revocation, and checks cleanup. It retains a tombstone; on
failure record the printed tenant ID and investigate before retrying.

## Step 23: DLQ failure and recovery

The user ran this against the Terraform stack with no other intended queue
traffic:

```powershell
python .\scripts\e2e-dlq-test.py
```

The script deliberately submits invalid training data and waits up to 30
minutes for the message to reach the DLQ. The original run reached the DLQ
after retries, leaving three trainer markers for
`dlq-drill-8dc69539cf8544ecbc4d95c22e5917be`. Queue counts used by the
script are approximate and do not guarantee isolation from other traffic.

Before recovery, review each request's CloudWatch log stream and establish
that its invocation has ended and cannot still write. The expected error
was `Training x values must vary`, raised before the model write. Do not
clear markers for uncertain work. The original recovery used the three
reviewed request IDs and the script required the tenant ID as confirmation:

```powershell
python .\scripts\e2e-dlq-test.py --resume dlq-drill-8dc69539cf8544ecbc4d95c22e5917be --recover `
  --reviewed-request-id efd563d1-1076-59b9-b8b7-00ae58ccf88c `
  --reviewed-request-id 6ca06c09-b791-5dc2-9a8a-0f76f0dc789d `
  --reviewed-request-id bbfcab86-2465-5109-bd43-c8f96e789185
```

These IDs describe the completed historical drill; **do not reuse them for
a new run**. Supply the new tenant and every reviewed request ID instead.
The script repairs the synthetic input, sends its message, removes the DLQ
message, waits for successful retraining, and removes matching reviewed
markers only after confirmation. Sending and DLQ deletion are non-atomic:
investigate errors or uncertain responses before retrying.

The recorded result was `Recovery and deletion passed; the tombstone
remains.` The drill passed for this synthetic case; it is not proof of
behavior under all concurrent or uncertain-write failures.

## Step 24: inspect a Terraform diff

The user temporarily changed the `memory_size` expression to:

```hcl
memory_size = each.key == "trainer" ? 256 : 128
```

`terraform -chdir=terraform plan` showed **0 to add, 1 to change, 0 to
destroy**, updating only trainer memory from 128 to 256 MB in place. The
plan was not applied. The configuration was restored to `memory_size = 128`;
a subsequent plan after S3 backend initialization reported no changes.

## Steps 25-26: documentation, publishing, and cleanup

The README and progress log were updated to reflect Terraform. Git publishing
has not been verified. Review tracked and untracked files before committing:
the progress and reproduction documents must be included if README links
to them. Do not commit credentials, local state, generated ZIPs, or provider
downloads.

The user approved deletion of the application stack, its
data, and its application log groups. A reviewed Terraform destroy plan
removed 54 application resources, including the two tenant tombstones.
Seven application CloudWatch log groups were then removed separately.
The named application resources were verified absent, and Terraform state
listed no resource addresses. The state bucket, historical state versions,
local state backup, budget, and AWS login were retained.

For any future teardown, first decide which data and tombstones to retain
and review pending queue work. `terraform destroy` can permanently delete
DynamoDB records and queue messages. The application bucket has
`force_destroy = false`, so a nonempty bucket prevents its deletion until
its objects are handled separately. Lambda-created CloudWatch log groups
are not managed by the current Terraform configuration and may remain.
Review the destroy plan and handle only explicitly approved data and
resources; then verify what remains. The separately created state bucket,
budget, and AWS login are outside this Terraform stack. Do not remove the
state bucket while Terraform still needs the state.

## Remote state setup and migration

The original Day 2 stack was built with local state. On 2026-11-24, a separate
bucket named `einstein-lite-tfstate-852168652094-usw2` was created for state.
The application bucket remains separate and must not have versioning enabled.

For the state bucket, all four public-access blocks, enabled versioning, and
AES-256 default encryption were verified. The target prefix had no object
versions or delete markers. The Terraform workspace was `default`, and the
local `terraform\terraform.tfstate.before-s3` backup matched the state file.
The S3 backend block was added to `versions.tf` and Terraform is now
initialized against the state bucket. The remote state object is versioned
and AES-256 encrypted. A read-only comparison found all 56 resource
instances and outputs matched the pre-migration local backup. A subsequent
Terraform plan showed no changes.

The remote state lineage differs from the backup lineage; the reason is not
confirmed. Retain the private local backup and do not force-push it into
the S3 backend. Lock-file support is configured; contention between two
simultaneous Terraform operations was not tested.

### Prepare a state bucket for a new account

The commands below describe the original bootstrap. Run them one at a time,
confirm the displayed account is correct, and stop if a command fails. The
bucket name is globally unique; if creation fails because it is taken, choose
a different name and use that exact name during initialization. Do not
reconfigure a bucket belonging to someone else.

```powershell
$account = aws sts get-caller-identity --query Account --output text
if ($LASTEXITCODE -ne 0 -or $account -notmatch '^\d{12}$') {
  throw "Could not determine the AWS account."
}
$account
$stateBucket = "einstein-lite-tfstate-$account-usw2"
aws s3api create-bucket --bucket $stateBucket --region us-west-2 --create-bucket-configuration LocationConstraint=us-west-2
```

Only after confirming successful creation in your account:

```powershell
aws s3api put-public-access-block --bucket $stateBucket --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true --region us-west-2
aws s3api put-bucket-versioning --bucket $stateBucket --versioning-configuration Status=Enabled --region us-west-2
aws s3api get-public-access-block --bucket $stateBucket
aws s3api get-bucket-versioning --bucket $stateBucket
aws s3api get-bucket-encryption --bucket $stateBucket
```

Verify all public-access blocks are true, versioning is enabled, and
encryption is configured. AWS recommends waiting 15 minutes after first
enabling versioning before object writes. Restrict bucket access using
appropriate IAM and bucket policies; versioning and public-access blocks do
not grant or restrict all authorized IAM users by themselves.

### Migrate an existing local state

Before adding the backend block, record the workspace and managed-resource
list while Terraform is still initialized with the local backend:

```powershell
terraform -chdir=terraform workspace show
terraform -chdir=terraform state list
```

If the backend block is already added and Terraform reports that backend
initialization is required, do not initialize blindly. Use previously
verified workspace information and inspect the local state backup before
proceeding. For this deployment, `default` was verified before the backend
block was added; a pre-migration resource list was not recorded.

Confirm the correct account, the bucket owner, and that the intended S3
state key has no existing versions or delete markers. Never overwrite
another deployment's state. Securely back up the local state without
overwriting an existing backup:

```powershell
$account = aws sts get-caller-identity --query Account --output text
if ($LASTEXITCODE -ne 0 -or $account -notmatch '^\d{12}$') {
  throw "Could not determine the AWS account."
}
$account
```

Confirm the account and set `$stateBucket` to the verified state bucket,
then run:

```powershell
aws s3api list-object-versions --bucket $stateBucket --prefix "einstein-lite/" --expected-bucket-owner $account --region us-west-2
if (Test-Path .\terraform\terraform.tfstate.before-s3) {
  Write-Error "Backup already exists; inspect it before continuing."
} else {
  Copy-Item .\terraform\terraform.tfstate .\terraform\terraform.tfstate.before-s3
}
```

Verify the backup matches the current state without displaying its content:

```powershell
(Get-FileHash .\terraform\terraform.tfstate).Hash -eq (Get-FileHash .\terraform\terraform.tfstate.before-s3).Hash
```

After the versioning propagation wait, initialize the configured backend:

```powershell
terraform -chdir=terraform init -migrate-state -backend-config="bucket=$stateBucket"
```

Review the prompt before authorizing a copy to S3. Migration changes where
Terraform stores state; it does not itself apply infrastructure changes.
The configuration sets key `einstein-lite/terraform.tfstate`, encryption,
and S3 lock-file support. The bucket name is supplied at initialization
because backend configuration cannot reference Terraform variables.

After a successful migration, verify the state object exists and inspect the
managed-resource list, comparing it with the pre-migration list if recorded.
Run formatting, validation, and a plan; investigate any unexpected changes
before applying:

```powershell
aws s3api head-object --bucket $stateBucket --key "einstein-lite/terraform.tfstate" --region us-west-2
terraform -chdir=terraform state list
terraform -chdir=terraform fmt
terraform -chdir=terraform validate
terraform -chdir=terraform plan
```

The expected plan is no changes if nothing else changed. The recorded
post-initialization plan showed no changes for this deployment. Retain the
private local backup until recovery is understood and confirmed. The state
bucket is bootstrapped separately and is
not destroyed with the application stack. Versioning and locking improve
recovery and coordination but do not by themselves make the application
production-ready.

For a fresh deployment with no existing local state, use
`terraform -chdir=terraform init -backend-config="bucket=$stateBucket"`
after preparing the bucket; do not use `-migrate-state` unless migrating
existing state.

## Known limitations

- IAM authenticates API callers, not their access to individual tenants.
- Ingest and trainer track work; failed or uncertain work blocks cleanup.
  An already-started prediction is untracked and can return or fail after
  revocation.
- The status update and deletion-queue send are separate. Failed or
  uncertain operations require manual investigation and recovery.
- Tenant cleanup does not purge logs, queue/DLQ messages, backups, or warm
  Lambda caches, and cannot handle versioned or suspended-versioning buckets.
- A successful synthetic lifecycle and DLQ drill do not establish exhaustive
  concurrency or uncertain-write coverage.
