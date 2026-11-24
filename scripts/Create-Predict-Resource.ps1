aws iam put-role-policy --role-name einstein-predict --policy-name PredictAccess --policy-document "file://predict-policy.json"
aws iam list-role-policies --role-name einstein-predict
aws iam get-role-policy --role-name einstein-predict --policy-name PredictAccess
