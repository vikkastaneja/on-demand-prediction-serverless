locals {
  api_routes = {
    onboard  = { route = "POST /tenants", source_path = "POST/tenants" }
    ingest   = { route = "POST /train", source_path = "POST/train" }
    predict  = { route = "GET /predict", source_path = "GET/predict" }
    offboard = { route = "DELETE /tenants/{tenant_id}", source_path = "DELETE/tenants/*" }
  }
}

resource "aws_apigatewayv2_api" "app" {
  name          = "einstein-lite-api"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_integration" "lambda" {
  for_each = local.api_routes

  api_id                 = aws_apigatewayv2_api.app.id
  integration_type       = "AWS_PROXY"
  integration_method     = "POST"
  integration_uri        = aws_lambda_function.app[each.key].invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "app" {
  for_each = local.api_routes

  api_id             = aws_apigatewayv2_api.app.id
  route_key          = each.value.route
  authorization_type = "AWS_IAM"
  target             = "integrations/${aws_apigatewayv2_integration.lambda[each.key].id}"
}

resource "aws_lambda_permission" "api" {
  for_each = local.api_routes

  statement_id  = "AllowApi-${each.key}"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.app[each.key].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.app.execution_arn}/*/${each.value.source_path}"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.app.id
  name        = "$default"
  auto_deploy = true
}

output "api_url" {
  value = aws_apigatewayv2_api.app.api_endpoint
}

output "training_bucket" {
  value = aws_s3_bucket.training.id
}
