# Day 1 deployment and reproduction guide

This records the manual AWS build, its final configuration, and how to rebuild
the application. Commands use Windows PowerShell. Run them from the repository
root unless a different directory is specified.

## Important before starting

- The original stack was deleted on 2026-11-23. Always check for existing
  resources before running creation commands: names may collide, and changing
  existing triggers or data can interrupt an application.
- The commands below are a **fresh-stack reconstruction**, not a replay of
  every original command. The first deployment was built incrementally; later
  coordinated offboarding changes replaced some code and settings. The exact
  commands for that later rollout were not all preserved.
- Infrastructure configuration and application behavior can be recreated; the
  original tenant records, models, data, API ID, generated bucket name, and
  deployment history will not be recreated automatically.
- AWS resource creation and testing can incur charges. Never put credentials
  in this document, source files, scripts, or Git.
- Account IDs, bucket names, URLs, and ARNs below are identifiers, not
  credentials. They would be visible to anyone who can read this file.

The original plan is [Collectors_Serverless_BuildPlan.md](../Collectors_Serverless_BuildPlan.md).
The detailed decisions and safe migration notes are in [PROGRESS.md](./PROGRESS.md).
The repository's initial commit was `d06f0ed`; these instructions refer to its
application files. `PROGRESS.md` and `BUILD_LOG.md` were untracked when this
guide was written.

## 1. What was running

Read-only inspection on 2026-11-23, before teardown, in account
`852168652094`, region `us-west-2`:

| Resource | Observed configuration |
|---|---|
| S3 | `einstein-lite-d5nyoz`; all four public-access blocks enabled; versioning has never been enabled |
| DynamoDB | `tenants` and `models`, both ACTIVE and on-demand |
| SQS | `training-jobs` and `tenant-deletions`, each with its own DLQ |
| Lambda | Seven functions, all ACTIVE; Python 3.11; 128 MB each |
| HTTP API | `einstein-lite-api`, ID `y7ttoduz60`, `$default` stage, auto-deploy enabled |
| API endpoint | `https://y7ttoduz60.execute-api.us-west-2.amazonaws.com` |
| API authorization | AWS IAM on all four routes; no per-tenant authorization |
| SQS triggers | Both mappings enabled, batch size 1, batching window 0 |
| S3 trigger | Object-created events under `models/` ending in `.json` invoke register |

This is a historical snapshot: the named application resources were
subsequently deleted. At inspection the queue counts were zero, but SQS
counts are approximate. Resources may incur charges even when idle.

To recheck, first make sure the account is correct:

```powershell
aws sts get-caller-identity
aws configure get region
aws lambda list-functions --region us-west-2
aws dynamodb list-tables --region us-west-2
aws sqs list-queues --region us-west-2
aws apigatewayv2 get-apis --region us-west-2
aws s3api get-bucket-versioning --bucket einstein-lite-d5nyoz
aws s3api get-bucket-notification-configuration --bucket einstein-lite-d5nyoz
aws lambda list-event-source-mappings --region us-west-2
```

If `aws` is unavailable in VS Code but installed at the original location,
add it to the current terminal's PATH:

```powershell
$env:Path += ";C:\Program Files\Amazon\AWSCLIV2"
aws --version
```

## 2. Prerequisites and design

1. Enable MFA, configure an AWS identity and CLI access, and set a budget alert.
   The original budget was $1 per month with an actual-spend alert at $0.01.
   The original CLI identity had administrator access; use appropriate
   permissions for your own environment.
2. Install AWS CLI v2, Python 3.11, and Terraform. Terraform was installed but
   **was not used to provision Day 1**.
3. Configure the AWS CLI and verify the account and region:

   ```powershell
   aws configure
   aws sts get-caller-identity
   aws configure get region
   python --version
   terraform --version
   ```

4. From the repository root, prepare the Python environment:

   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

Design decisions:

- Two tables: `tenants` with partition key `tenant_id`; `models` with partition
  key `tenant_id` and sort key `version`. All keys are strings.
- Onboarding returns 201 for a new tenant, 204 for an existing ACTIVE tenant,
  and 409 for a REVOKED or DELETED tenant.
- Offboarding transitions ACTIVE -> REVOKED -> DELETED. The tenant record
  and approval details remain as a tombstone.
- Ingest and trainer track in-flight work. Cleanup is blocked while work is
  outstanding or uncertain. Model registration checks ACTIVE atomically.
- Failed or uncertain work requires manual review; the status update and
  deletion-queue send are not atomic.

## 3. Fresh-stack preparation

The original scripts and policy JSONs contain the original account ID, region,
resource names, and bucket name. Before using them in a different environment:

1. Choose an isolated account or verify that the fixed table, queue, role, and
   function names do not already exist. These names are not automatically
   prefixed for isolation.
2. Create a globally unique bucket and record its name. S3 bucket versioning
   must never have been enabled: the delete worker rejects enabled **and
   suspended** versioning.
3. Review all seven `scripts\*-policy.json` files and replace account, region,
   table, queue, and bucket identifiers as appropriate. Review
   `training-attrs.json` and `deletions-attrs.json` and replace the DLQ ARNs.
   Check every policy before applying it.
4. The DLQ drill also has a hard-coded account check in
   [e2e-dlq-test.py](./scripts/e2e-dlq-test.py); it must be reviewed and
   adjusted for another account before use. The scripts use `us-west-2`.
5. Execute commands one at a time and stop on any error. `aws` commands can
   have side effects even if a later command fails.

## 4. S3, DynamoDB, and SQS

The original creation commands are saved as PowerShell scripts under
`scripts\`. They use relative `file://` paths, so run them from that folder.

```powershell
Push-Location .\scripts
.\Create-S3-Buckets.ps1
.\Create-DynamoDB-Tables.ps1
.\Create-SQS-DLQs.ps1
```

Record the printed bucket name and DLQ ARNs. Update the policy and queue JSON
files as described above, then:

```powershell
.\Create-SQS-MainQs.ps1
Pop-Location
```

The S3 script generates `einstein-lite-<random>` and enables all four
public-access blocks. The original bucket was `einstein-lite-d5nyoz`.
The original table and queue settings were:

| Resource | Settings |
|---|---|
| `tenants` | `tenant_id` string partition key; PAY_PER_REQUEST |
| `models` | `tenant_id` string partition key, `version` string sort key; PAY_PER_REQUEST |
| `training-jobs` | visibility 360 seconds; `training-jobs-dlq`; max receive count 3 |
| `tenant-deletions` | visibility 300 seconds; `tenant-deletions-dlq`; max receive count 3 |
| Both DLQs | visibility 30 seconds in the observed deployment |

Verify the tables are ACTIVE and inspect queue attributes:

```powershell
aws dynamodb describe-table --table-name tenants --query Table.TableStatus --region us-west-2
aws dynamodb describe-table --table-name models --query Table.TableStatus --region us-west-2
$url = aws sqs get-queue-url --queue-name training-jobs --region us-west-2 --query QueueUrl --output text
aws sqs get-queue-attributes --queue-url $url --attribute-names All --region us-west-2
$url = aws sqs get-queue-url --queue-name tenant-deletions --region us-west-2 --query QueueUrl --output text
aws sqs get-queue-attributes --queue-url $url --attribute-names All --region us-west-2
```

The scripts are **creation** scripts, not safe reconciliation tools. Do not
rerun them against the live stack merely to verify it.

## 5. IAM roles and policies

Seven execution roles share [lambda-trust.json](./scripts/lambda-trust.json)
and the AWS-managed `AWSLambdaBasicExecutionRole` logging policy. Each also
has one resource-specific inline policy:

| Role | Inline policy | Policy file |
|---|---|---|
| `einstein-onboard` | `TenantOnboarding` | [onboard-policy.json](./scripts/onboard-policy.json) |
| `einstein-ingest` | `TenantIngest` | [ingest-policy.json](./scripts/ingest-policy.json) |
| `einstein-trainer` | `TrainerAccess` | [trainer-policy.json](./scripts/trainer-policy.json) |
| `einstein-register` | `RegisterAccess` | [register-policy.json](./scripts/register-policy.json) |
| `einstein-predict` | `PredictAccess` | [predict-policy.json](./scripts/predict-policy.json) |
| `einstein-offboard` | `OffboardAccess` | [offboard-policy.json](./scripts/offboard-policy.json) |
| `einstein-delete-worker` | `DeleteWorkerAccess` | [delete-worker-policy.json](./scripts/delete-worker-policy.json) |

After reviewing and adjusting those files, create the roles and policies:

```powershell
Push-Location .\scripts
.\Create-Roles.ps1
.\Create-Onboard-Policy.ps1
aws iam put-role-policy --role-name einstein-ingest --policy-name TenantIngest --policy-document "file://ingest-policy.json"
.\Create-Trainer-Resource.ps1
.\Create-Register-Resource.ps1
.\Create-Predict-Resource.ps1
.\Create-Offboard-Resource.ps1
.\Create-Delete-Worker-Policy.ps1
Pop-Location
```

Use the explicit ingest command above: `Create-Ingest-Resource.ps1` contains
two `--policy-name` arguments and should not be replayed as written.
`put-role-policy` replaces an inline policy with the same name; do not use it
on the existing stack without reviewing the impact.

## 6. Lambda code and configuration

The first Day 1 deployment packaged individual files. During the coordinated
offboarding rollout, six functions were changed to a ZIP containing the
`src` package. Predict remained a root-level `predict.py` ZIP. Do not replay
the older single-file commands for ingest or trainer: they now import
`src.work_tracking`.

The final observed settings were:

| Function and role | Handler | Timeout | Environment variables |
|---|---|---:|---|
| `einstein-onboard` | `src.onboard.lambda_handler` | 15 s | `TENANTS_TABLE=tenants` |
| `einstein-ingest` | `src.ingest.lambda_handler` | 15 s | `TENANTS_TABLE`, `TRAINING_BUCKET`, `TRAINING_QUEUE_URL` |
| `einstein-trainer` | `src.trainer.lambda_handler` | 15 s | `TENANTS_TABLE`, `TRAINING_BUCKET` |
| `einstein-register` | `src.register.lambda_handler` | 15 s | `TENANTS_TABLE`, `MODELS_TABLE` |
| `einstein-predict` | `predict.lambda_handler` | 15 s | `TENANTS_TABLE`, `MODELS_TABLE`, `TRAINING_BUCKET` |
| `einstein-offboard` | `src.offboard.lambda_handler` | 15 s | `TENANTS_TABLE`, `DELETION_QUEUE_URL` |
| `einstein-delete-worker` | `src.delete_worker.lambda_handler` | 50 s | `TENANTS_TABLE`, `MODELS_TABLE`, `TRAINING_BUCKET` |

The original trainer was initially described with a 60-second timeout, but
the final deployed timeout is **15 seconds**. All functions use Python 3.11,
128 MB, and the same-named role. The table values are `tenants` and `models`.
The bucket and queue URLs must point to the new stack.

Create fresh ZIPs from the repository root; the packaging script refuses to
overwrite an existing output:

```powershell
python .\scripts\package_lambdas.py .\day1-src-bundle.zip
Compress-Archive -Path .\src\predict.py -DestinationPath .\day1-predict.zip
```

For a **new, empty stack only**, the following reconstructs the observed
Lambda configuration. Replace the bucket with the newly created one and
verify the account returned by STS before running:

```powershell
$region = "us-west-2"
$account = aws sts get-caller-identity --query Account --output text
$bucket = "REPLACE-WITH-YOUR-NEW-BUCKET"
$trainingUrl = aws sqs get-queue-url --queue-name training-jobs --region $region --query QueueUrl --output text
$deletionUrl = aws sqs get-queue-url --queue-name tenant-deletions --region $region --query QueueUrl --output text
```

Stop if any command fails or a value is wrong. Then create each function:

```powershell
$functions = @(
  @{ Name="onboard"; Handler="src.onboard.lambda_handler"; Timeout=15; Zip="day1-src-bundle.zip"; Vars="TENANTS_TABLE=tenants" },
  @{ Name="ingest"; Handler="src.ingest.lambda_handler"; Timeout=15; Zip="day1-src-bundle.zip"; Vars="TENANTS_TABLE=tenants,TRAINING_BUCKET=$bucket,TRAINING_QUEUE_URL=$trainingUrl" },
  @{ Name="trainer"; Handler="src.trainer.lambda_handler"; Timeout=15; Zip="day1-src-bundle.zip"; Vars="TENANTS_TABLE=tenants,TRAINING_BUCKET=$bucket" },
  @{ Name="register"; Handler="src.register.lambda_handler"; Timeout=15; Zip="day1-src-bundle.zip"; Vars="TENANTS_TABLE=tenants,MODELS_TABLE=models" },
  @{ Name="predict"; Handler="predict.lambda_handler"; Timeout=15; Zip="day1-predict.zip"; Vars="TENANTS_TABLE=tenants,MODELS_TABLE=models,TRAINING_BUCKET=$bucket" },
  @{ Name="offboard"; Handler="src.offboard.lambda_handler"; Timeout=15; Zip="day1-src-bundle.zip"; Vars="TENANTS_TABLE=tenants,DELETION_QUEUE_URL=$deletionUrl" },
  @{ Name="delete-worker"; Handler="src.delete_worker.lambda_handler"; Timeout=50; Zip="day1-src-bundle.zip"; Vars="TENANTS_TABLE=tenants,MODELS_TABLE=models,TRAINING_BUCKET=$bucket" }
)
foreach ($f in $functions) {
  $name = "einstein-$($f.Name)"
  $role = "arn:aws:iam::${account}:role/$name"
  aws lambda create-function --function-name $name --runtime python3.11 --handler $f.Handler --role $role --zip-file "fileb://$($f.Zip)" --timeout $f.Timeout --memory-size 128 --environment "Variables={$($f.Vars)}" --region $region
  if ($LASTEXITCODE -ne 0) { throw "Creation failed: $name" }
  aws lambda wait function-active-v2 --function-name $name --region $region
  if ($LASTEXITCODE -ne 0) { throw "Function did not become active: $name" }
}
```

IAM role propagation can delay creation; investigate errors before retrying.
Verify handlers and environment variables with `aws lambda
get-function-configuration --function-name <name> --region us-west-2`.
The predict function originally had the wrong `register.lambda_handler`;
correcting it resolved its import error.

## 7. Event sources

Connect each main queue to its worker **only after** the function and role
are ready. Enabling a mapping starts processing queued messages.

```powershell
$trainingArn = aws sqs get-queue-attributes --queue-url $trainingUrl --attribute-names QueueArn --region $region --query Attributes.QueueArn --output text
$deletionArn = aws sqs get-queue-attributes --queue-url $deletionUrl --attribute-names QueueArn --region $region --query Attributes.QueueArn --output text
aws lambda create-event-source-mapping --function-name einstein-trainer --event-source-arn $trainingArn --batch-size 1 --region $region
aws lambda create-event-source-mapping --function-name einstein-delete-worker --event-source-arn $deletionArn --batch-size 1 --region $region
aws lambda list-event-source-mappings --region $region
```

For the S3-to-register event:

1. Grant the bucket permission to invoke register:

   ```powershell
   aws lambda add-permission --function-name einstein-register --statement-id AllowS3Models --action lambda:InvokeFunction --principal s3.amazonaws.com --source-arn "arn:aws:s3:::$bucket" --source-account $account --region $region
   ```

2. In S3, open the new bucket, **Properties -> Event notifications -> Create
   event notification**. Select all object-created events, prefix `models/`,
   suffix `.json`, and Lambda destination `einstein-register`. Save it.
3. Verify with `aws s3api get-bucket-notification-configuration --bucket
   <bucket>`. Existing objects do not generate events retroactively.

The original bucket had two equivalent S3 invoke-permission statements. One
correctly scoped permission is sufficient for a fresh stack.

## 8. HTTP API

The API was created manually in the API Gateway console. Recreate an **HTTP
API** with a `$default` stage and auto-deploy enabled. Create Lambda proxy
integrations with payload format `2.0` and these routes:

| Route | Lambda | Authorization |
|---|---|---|
| `POST /tenants` | `einstein-onboard` | AWS_IAM |
| `POST /train` | `einstein-ingest` | AWS_IAM |
| `GET /predict` | `einstein-predict` | AWS_IAM |
| `DELETE /tenants/{tenant_id}` | `einstein-offboard` | AWS_IAM |

Each function also needs a Lambda resource policy permitting API Gateway to
invoke it, scoped to the corresponding API, method, and route. The console
may add this when connecting an integration; verify with:

```powershell
aws lambda get-policy --function-name einstein-onboard --region us-west-2
aws lambda get-policy --function-name einstein-ingest --region us-west-2
aws lambda get-policy --function-name einstein-predict --region us-west-2
aws lambda get-policy --function-name einstein-offboard --region us-west-2
```

Record the new API ID and endpoint. If a function is missing its API Gateway
permission, add the corresponding statement below. Do not add a duplicate
statement when a correctly scoped one already exists.

```powershell
$api = "REPLACE-WITH-NEW-API-ID"
aws lambda add-permission --function-name einstein-onboard --statement-id "apigw-onboard-$api" --action lambda:InvokeFunction --principal apigateway.amazonaws.com --source-arn "arn:aws:execute-api:${region}:${account}:${api}/*/POST/tenants" --region $region
aws lambda add-permission --function-name einstein-ingest --statement-id "apigw-ingest-$api" --action lambda:InvokeFunction --principal apigateway.amazonaws.com --source-arn "arn:aws:execute-api:${region}:${account}:${api}/*/POST/train" --region $region
aws lambda add-permission --function-name einstein-predict --statement-id "apigw-predict-$api" --action lambda:InvokeFunction --principal apigateway.amazonaws.com --source-arn "arn:aws:execute-api:${region}:${account}:${api}/*/GET/predict" --region $region
aws lambda add-permission --function-name einstein-offboard --statement-id "apigw-offboard-$api" --action lambda:InvokeFunction --principal apigateway.amazonaws.com --source-arn "arn:aws:execute-api:${region}:${account}:${api}/*/DELETE/tenants/*" --region $region
```

Inspect routes and integrations with:

```powershell
$api = "REPLACE-WITH-NEW-API-ID"
aws apigatewayv2 get-routes --api-id $api --region us-west-2
aws apigatewayv2 get-integrations --api-id $api --region us-west-2
aws apigatewayv2 get-stages --api-id $api --region us-west-2
```

The original API returned 403 for an unsigned request. A signed prediction
returned 200 and `11.5`. IAM authenticates callers but does not restrict an
authorized caller to a particular tenant.

## 9. Validation and operational recovery

Local tests, from the repository root:

```powershell
python -m unittest discover -s tests -v
```

The recorded Day 1 run passed 53 tests. For AWS tests, set these for **your
new stack** and ensure your IAM identity can invoke the API and inspect the
S3 and DynamoDB resources:

```powershell
$env:EINSTEIN_API_URL = "https://REPLACE-WITH-NEW-API-ID.execute-api.us-west-2.amazonaws.com"
$env:EINSTEIN_TRAINING_BUCKET = "REPLACE-WITH-YOUR-NEW-BUCKET"
python .\scripts\e2e.py
```

The end-to-end script creates a real synthetic tenant, submits two data
points, checks prediction `11.5`, revokes the tenant, checks train/predict
rejection and cleanup, and retains a DELETED tombstone. If it fails, record
the printed tenant ID and investigate before retrying.

To test an existing ACTIVE tenant's prediction:

```powershell
python .\scripts\api-request-test.py YOUR-TENANT-ID 5
```

### DLQ drill

The recorded failure, repair, redrive, and deletion drill passed. It operates
on a **shared queue**, deliberately creates failed work and markers, and
changes AWS data. Review [e2e-dlq-test.py](./scripts/e2e-dlq-test.py), its
account check, queue state, and permissions before running it in a controlled
environment:

```powershell
python .\scripts\e2e-dlq-test.py
```

The failure phase prints the drill tenant and request IDs and leaves the
message and markers in place. Review each invocation and any uncertain S3
write before attempting recovery. Only after that review, supply **all**
reviewed request IDs; the script asks for the tenant ID as confirmation:

```powershell
python .\scripts\e2e-dlq-test.py --resume DRILL-TENANT-ID --recover --reviewed-request-id REQUEST-ID-1 --reviewed-request-id REQUEST-ID-2
```

Repeat `--reviewed-request-id` for every reviewed marker. The script does not
review the logs for you. Sending a repaired message and deleting the DLQ
message are separate operations; investigate uncertain outcomes before
retrying.

### Pending offboarding

Inspect a tenant's tracking state without changing it:

```powershell
python .\scripts\reconcile_deletions.py TENANT-ID --region us-west-2
```

The script can requeue only a REVOKED tenant with initialized, empty work
tracking, using `--queue-url <deletion-queue-url>`. It does not remove markers.
Never remove a marker unless the invocation and any uncertain S3 request
can no longer write.

### Results and limitations

- One measured predict cold initialization was 267.72 ms; a warm handler
  duration in the same execution environment was 309.60 ms. These are
  individual observations, not a benchmark.
- Prediction is read-only and untracked; one already started can return or
  fail after revocation.
- Cleanup removes raw/model objects and model rows, but not logs, queue or
  DLQ messages, backups, or warm Lambda caches.
- The deployed synthetic test did not simulate an actual timed-out S3 write
  or all possible concurrent executions.

## 10. Teardown and Day 2

The original application stack was deleted on 2026-11-23 with explicit
approval. This included four S3 objects, five tenant records, one model
record, the seven application log groups, and the application infrastructure.
No DynamoDB backups were found and point-in-time recovery was disabled. The
named resources were verified absent afterward; the budget was retained.

Before deleting, importing, or replacing any future deployment, inventory
the live stack, identify data and tombstones to retain, review backups and
costs, and decide on a migration approach.
Deleting tables or buckets can permanently remove data. Existing writers
must be quiesced before a migration involving the deletion protocol:

1. Disable the deletion worker and block all legacy writers and entry points,
   including event sources and direct invocations. Establish that no old
   invocation or uncertain S3 request can still write; a timeout alone is
   not proof. If this cannot be established, leave deletion disabled.
2. Take recoverable copies of code, configuration, policies, and required
   data. Deploy the coordinated functions, registration guard, and IAM
   policies while writers remain blocked; leave deletion processing disabled.
3. Only after legacy writers are demonstrably quiescent, initialize tracking
   on existing ACTIVE or REVOKED tenant records that lack both tracking
   fields. Never overwrite an existing marker map. The two original ACTIVE
   tenants were already initialized during Day 1; do not initialize them again.
4. Validate the deployed protocol with isolated data and the actual Lambda
   roles. Account for queued S3 notifications, then enable coordinated entry
   points and event sources. On failure, keep writers and deletion disabled
   until recovery is safe.

For step 3, after verifying the account, region, tenant ID, and the precautions
above, this was the documented conditional one-time initialization example:

```powershell
$env:TENANT_TO_INITIALIZE = "VERIFIED-TENANT-ID"
@'
import boto3
import os

boto3.resource("dynamodb", region_name="us-west-2").Table("tenants").update_item(
    Key={"tenant_id": os.environ["TENANT_TO_INITIALIZE"]},
    UpdateExpression="SET #ready = :ready, #work = :empty",
    ConditionExpression=(
        "#status IN (:active, :revoked) AND "
        "attribute_not_exists(#ready) AND attribute_not_exists(#work)"
    ),
    ExpressionAttributeNames={
        "#ready": "work_tracking_ready", "#work": "inflight_work", "#status": "status"
    },
    ExpressionAttributeValues={
        ":ready": True, ":empty": {}, ":active": "ACTIVE", ":revoked": "REVOKED"
    },
)
'@ | .\venv\Scripts\python.exe -
```

Investigate a conditional failure; do not force or overwrite the update.

Day 2 is intended to rebuild the stack in Terraform. Do not apply a new
configuration to any existing resources until the import-versus-rebuild
decision and its consequences have been reviewed.
