aws iam put-role-policy --role-name einstein-offboard --policy-name OffboardAccess --policy-document "file://offboard-policy.json"
aws iam list-role-policies --role-name einstein-offboard
aws iam get-role-policy --role-name einstein-offboard --policy-name OffboardAccess
