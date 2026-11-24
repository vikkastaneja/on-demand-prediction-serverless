aws iam put-role-policy --role-name einstein-onboard --policy-name TenantOnboarding --policy-document "file://onboard-policy.json"

aws iam list-attached-role-policies --role-name einstein-onboard
aws iam list-role-policies --role-name einstein-onboard