aws iam put-role-policy --role-name einstein-ingest --policy-name einstein-ingest --policy-name TenantIngest --policy-document "file://ingest-policy.json"

aws iam list-role-policies --role-name einstein-ingest

aws iam get-role-policy --role-name einstein-ingest --policy-name TenantIngest
