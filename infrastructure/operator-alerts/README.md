# Operator alerts on AWS

The existing EC2 service continues writing disruptions and audit entries together. DynamoDB Streams delivers new audit records to Lambda. Lambda publishes a summary to EventBridge when a simulated delay or cancellation reopens bookings. The EventBridge rule sends that summary to an SNS topic for confirmed demo operators. The email includes the service, count, revision, and alert ID. Stream retries may repeat a notification with the same alert ID.

## Deploy in the existing AWS account

1. Select the region of the existing `FogRecover` table. In **DynamoDB → Tables → FogRecover → Exports and streams**, enable **DynamoDB stream** with **New image** if the stream is disabled. An existing stream with **New and old images** also works. If another application uses a stream with a different view, coordinate before changing it. [DynamoDB Streams](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Streams.html)
2. Package the two deployment inputs from the repository root. In the same region, open **AWS CloudShell** with an account authorized to deploy CloudFormation, Lambda, EventBridge, SNS, and the Lambda execution role. Use **Actions → Upload file** to upload the resulting ZIP. The stack creates billable AWS resources and a SAM packaging bucket may be created if needed. [CloudShell tools](https://docs.aws.amazon.com/cloudshell/latest/userguide/vm-specs.html) · [SAM deploy](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/sam-cli-command-reference-sam-deploy.html)

   ```powershell
   Compress-Archive -Path 'infrastructure/operator-alerts/template.yaml','infrastructure/operator-alerts/worker' `
     -DestinationPath 'fogrecover-operator-alerts.zip'
   ```
3. Run the following in CloudShell. Change the region or table name if the live deployment uses different values.

```bash
REGION=ap-south-1
TABLE=FogRecover
STACK=fogrecover-operator-alerts
unzip -o ~/fogrecover-operator-alerts.zip -d ~/fogrecover-operator-alerts
cd ~/fogrecover-operator-alerts

STREAM_ARN=$(aws dynamodb describe-table --region "$REGION" --table-name "$TABLE" \
  --query 'Table.LatestStreamArn' --output text)
printf '%s\n' "$STREAM_ARN"
```

Check that the ARN ends in a `/stream/<timestamp>` segment. If it says `None`, enable the stream and run the lookup again. Then deploy:

```bash
sam deploy --template-file template.yaml --resolve-s3 --stack-name "$STACK" \
  --region "$REGION" --capabilities CAPABILITY_IAM --confirm-changeset \
  --parameter-overrides AuditStreamArn="$STREAM_ARN"
```

4. In **CloudFormation → fogrecover-operator-alerts → Outputs**, copy `OperatorTopicArn`. Find it under **Amazon SNS → Topics**. Choose **Create subscription**, set **Protocol** to **Email**, enter the demo operator's email address, and create the subscription. Open the email and choose **Confirm subscription**. [SNS email subscription setup](https://docs.aws.amazon.com/sns/latest/dg/sns-email-notifications.html)
5. In **Lambda**, open the stack's alert publisher and check that its DynamoDB trigger is **Enabled**. Check that the SNS subscription is **Confirmed**.

## Verify the real email

Use a fresh standard scenario with 50 passengers and the default 60-minute threshold. Delay original service `TR101` by 60 minutes. The API should reopen 25 bookings and move the scenario to revision 2. The email should identify a simulated delay on `TR101`, report 25 reopened bookings at revision 2, and prompt the operator to generate and approve a new recovery plan. Generate and approve the plan in the same scenario. Check the alert publisher's CloudWatch logs if the email does not arrive. A confirmed recipient can report the matching subject/body without sharing their address.

## Remove the integration

Delete the `fogrecover-operator-alerts` CloudFormation stack when the notifications are no longer needed. The existing EC2 deployment and DynamoDB table are outside the stack. Disable the stream separately only if this integration was its sole consumer.
