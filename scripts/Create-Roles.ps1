$roles = @(
    "einstein-onboard",
    "einstein-ingest",
    "einstein-trainer",
    "einstein-register",
    "einstein-predict",
    "einstein-offboard",
    "einstein-delete-worker"
)

foreach ($role in $roles) {
    aws iam create-role --role-name $role --assume-role-policy-document "file://lambda-trust.json"
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Failed to create $role"; break
    }

    aws iam attach-role-policy --role-name $role --policy-arn "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Failed to attach logging policy to $role"; break
    }
}
