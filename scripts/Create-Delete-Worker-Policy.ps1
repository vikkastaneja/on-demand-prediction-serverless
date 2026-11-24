aws iam put-role-policy --role-name einstein-delete-worker --policy-name DeleteWorkerAccess --policy-document "file://delete-worker-policy.json"
aws iam list-role-policies --role-name einstein-delete-worker
aws iam get-role-policy --role-name einstein-delete-worker --policy-name DeleteWorkerAccess
