# Read-only snapshot of the live build for STATE.md updates.
# Writes names, ARNs, settings and counts only: no secret values are read.
# Usage (repo root, PowerShell, after `aws sso login` if needed):
#   .\scripts\state_snapshot.ps1
# Output: docs/evidence/state-snapshot-<yyyyMMdd-HHmm>.txt (UTF-8)
param([string]$Out = "docs/evidence/state-snapshot-$(Get-Date -Format yyyyMMdd-HHmm).txt")

$ErrorActionPreference = "Continue"
$Fw = "finops-framework"
$Fd = "finops-foundation"
$State = "finops-resource-state"
$Statuses = "DETECTED", "EXCLUDED", "IN_PROGRESS", "PENDING_APPROVAL", "REJECTED",
            "SNAPSHOT_PENDING", "REMEDIATED", "RESOLVED", "FAILED"
# Windows PowerShell 5.1 drops bare double quotes when it passes an argument to
# aws.exe, so every JSON argument carries \" (the same form used on the command line).
$Names = '{\"#s\":\"status\"}'

function Section([string]$name, [scriptblock]$body) {
    "=== $name" | Out-File -FilePath $Out -Append -Encoding utf8
    & $body 2>&1 | Out-File -FilePath $Out -Append -Encoding utf8 -Width 500
}

"=== snapshot $(Get-Date -Format o)" | Out-File -FilePath $Out -Encoding utf8

Section "git" { git log --oneline -12; "--- status"; git status --short }
Section "stacks" {
    foreach ($s in $Fd, $Fw) {
        aws cloudformation describe-stacks --stack-name $s --query "Stacks[0].[StackName,StackStatus,LastUpdatedTime]" --output text
    }
}
Section "framework parameters" { aws cloudformation describe-stacks --stack-name $Fw --query "Stacks[0].Parameters[].[ParameterKey,ParameterValue]" --output text }
Section "framework outputs" { aws cloudformation describe-stacks --stack-name $Fw --query "Stacks[0].Outputs[].[OutputKey,OutputValue]" --output text }
Section "foundation parameters" { aws cloudformation describe-stacks --stack-name $Fd --query "Stacks[0].Parameters[].[ParameterKey,ParameterValue]" --output text }
Section "foundation outputs" { aws cloudformation describe-stacks --stack-name $Fd --query "Stacks[0].Outputs[].[OutputKey,OutputValue]" --output text }
Section "exports" { aws cloudformation list-exports --query "Exports[].[Name,Value]" --output text }
Section "lambda functions" {
    aws lambda list-functions --query "Functions[?starts_with(FunctionName,'finops-')].[FunctionName,Runtime,Architectures[0],MemorySize,Timeout,Layers[0].Arn,LastModified]" --output text
}
Section "remediator env" { aws lambda get-function-configuration --function-name finops-remediator --query "Environment.Variables" --output json }
Section "approval handler env" { aws lambda get-function-configuration --function-name finops-approval-handler --query "Environment.Variables" --output json }
Section "remediator event invoke config" { aws lambda get-function-event-invoke-config --function-name finops-remediator --query "[MaximumRetryAttempts,MaximumEventAgeInSeconds]" --output text }
Section "function url" { aws lambda get-function-url-config --function-name finops-approval-handler --query "[FunctionUrl,AuthType]" --output text }
Section "handler resource policy actions" {
    (aws lambda get-policy --function-name finops-approval-handler --query Policy --output text | ConvertFrom-Json).Statement |
        ForEach-Object { "$($_.Sid)  $($_.Action)  $($_.Principal.Service)$($_.Principal)" }
}
Section "layers" { aws lambda list-layer-versions --layer-name finops-common --query "LayerVersions[].[Version,LayerVersionArn,CreatedDate]" --output text }
Section "schedules" {
    $sched = aws scheduler list-schedules --name-prefix finops- --query "Schedules[].Name" --output text
    foreach ($n in ($sched -split "\s+" | Where-Object { $_ })) {
        aws scheduler get-schedule --name $n --query "[Name,State,ScheduleExpression,ScheduleExpressionTimezone,Target.Arn]" --output text
    }
}
Section "alarms" { aws cloudwatch describe-alarms --alarm-name-prefix finops- --query "MetricAlarms[].[AlarmName,StateValue]" --output text }
Section "tables" {
    foreach ($t in $State, "finops-approvals") {
        aws dynamodb describe-table --table-name $t --query "Table.[TableName,TableStatus,BillingModeSummary.BillingMode,ItemCount]" --output text
        aws dynamodb describe-table --table-name $t --query "Table.KeySchema[].[AttributeName,KeyType]" --output text
        aws dynamodb describe-table --table-name $t --query "Table.GlobalSecondaryIndexes[].[IndexName,KeySchema[0].AttributeName,KeySchema[1].AttributeName,Projection.ProjectionType]" --output text
        aws dynamodb describe-time-to-live --table-name $t --query "TimeToLiveDescription.[TimeToLiveStatus,AttributeName]" --output text
    }
}
Section "state records by status" {
    foreach ($st in $Statuses) {
        $vals = "{\`":s\`":{\`"S\`":\`"$st\`"}}"
        $n = aws dynamodb query --table-name $State --index-name status-index --key-condition-expression "#s = :s" --expression-attribute-names $Names --expression-attribute-values $vals --select COUNT --query Count --output text
        "$st $n"
    }
}
Section "non-RESOLVED records (waste, arn, status, action, saving, snapshot)" {
    foreach ($st in $Statuses | Where-Object { $_ -ne "RESOLVED" }) {
        $vals = "{\`":s\`":{\`"S\`":\`"$st\`"}}"
        aws dynamodb query --table-name $State --index-name status-index --key-condition-expression "#s = :s" --expression-attribute-names $Names --expression-attribute-values $vals --query "Items[].[waste_type.S,resource_arn.S,status.S,action_taken.S,est_monthly_saving_usd.N,snapshot_id.S]" --output text
    }
}
Section "approvals table item count" { aws dynamodb scan --table-name finops-approvals --select COUNT --query Count --output text }
Section "sns subscriptions" { aws sns list-subscriptions --query "Subscriptions[?contains(TopicArn,'finops')].[TopicArn,Protocol,Endpoint,SubscriptionArn]" --output text }
# Step 4.7: the email subscriptions must survive a framework delete unchanged.
Section "email subscriptions (authenticated)" {
    $subs = aws sns list-subscriptions --query "Subscriptions[?contains(TopicArn,'finops') && Protocol=='email'].SubscriptionArn" --output text
    foreach ($a in ($subs -split "\s+" | Where-Object { $_ -and $_ -ne "None" })) {
        "$a  ConfirmationWasAuthenticated=" + (aws sns get-subscription-attributes --subscription-arn $a --query "Attributes.ConfirmationWasAuthenticated" --output text)
    }
}
# Step 4.7: record counts under each prefix the framework writes (foundation buckets).
Section "s3 record counts" {
    $audit = aws cloudformation describe-stacks --stack-name $Fd --query "Stacks[0].Outputs[?OutputKey=='AuditBucketName'].OutputValue" --output text
    $reports = aws cloudformation describe-stacks --stack-name $Fd --query "Stacks[0].Outputs[?OutputKey=='ReportsBucketName'].OutputValue" --output text
    foreach ($p in @(@($audit, "remediation-audit/"), @($reports, "findings/"), @($reports, "anomalies/"),
                     @($reports, "costs/"), @($reports, "dashboard/"))) {
        $keys = aws s3api list-objects-v2 --bucket $p[0] --prefix $p[1] --query "Contents[].Key" --output text
        $n = @($keys -split "\s+" | Where-Object { $_ -and $_ -ne "None" }).Count
        "$($p[0])/$($p[1])  $n"
    }
}
Section "secrets (names only)" { aws secretsmanager list-secrets --query "SecretList[].[Name,ARN]" --output text }
Section "buckets" { aws s3api list-buckets --query "Buckets[?starts_with(Name,'finops-')].Name" --output text }
Section "log groups" { aws logs describe-log-groups --log-group-name-prefix /aws/lambda/finops- --query "logGroups[].[logGroupName,retentionInDays]" --output text }
Section "iam roles" { (aws iam list-roles --query "Roles[?starts_with(RoleName,'finops-framework-')].RoleName" --output text) -split "\s+" | Where-Object { $_ } }
Section "remediator role statements" {
    $r = aws iam list-roles --query "Roles[?starts_with(RoleName,'finops-framework-RemediatorRole')].RoleName | [0]" --output text
    aws iam get-role-policy --role-name $r --policy-name finops-remediator --query "PolicyDocument.Statement[].Sid" --output text
}
Section "test resources (both regions)" {
    foreach ($rg in "ap-southeast-1", "us-east-1") {
        "-- $rg"
        "instances (not terminated): " + (aws ec2 describe-instances --region $rg --filters "Name=instance-state-name,Values=pending,running,stopping,stopped" --query "Reservations[].Instances[].InstanceId" --output text)
        "volumes: " + (aws ec2 describe-volumes --region $rg --query "Volumes[].VolumeId" --output text)
        "addresses: " + (aws ec2 describe-addresses --region $rg --query "Addresses[].AllocationId" --output text)
        "ebs snapshots (self): " + (aws ec2 describe-snapshots --region $rg --owner-ids self --query "Snapshots[].SnapshotId" --output text)
        "rds instances: " + (aws rds describe-db-instances --region $rg --query "DBInstances[].DBInstanceIdentifier" --output text)
        "rds manual snapshots: " + (aws rds describe-db-snapshots --region $rg --snapshot-type manual --query "DBSnapshots[].DBSnapshotIdentifier" --output text)
    }
}
Write-Host "Snapshot written to $Out"
