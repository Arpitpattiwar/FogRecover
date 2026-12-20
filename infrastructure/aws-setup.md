# Deploy FogRecover on EC2

Use these steps for a private demo. The website binds to the EC2 loopback interface, and operators reach it through an authenticated SSH tunnel.

## 1. Create the table

From an authorized AWS CLI session, select the region and create an on-demand table with string partition key `PK` and string sort key `SK`. Use a dedicated demo table. Review EC2, EBS, DynamoDB, data transfer, and public IPv4 pricing for the account and region. An AWS budget alert tracks spend and usage. [DynamoDB CLI examples](https://docs.aws.amazon.com/cli/latest/userguide/cli_dynamodb_code_examples.html) · [AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html) · [Public IPv4 pricing](https://aws.amazon.com/vpc/pricing/)

In the AWS console, open **DynamoDB → Tables → Create table**. Enter `FogRecover`, add `PK` and `SK` with type **String**, choose **On-demand**, and wait for the table to become **Active**. Copy its ARN from the table details.

```bash
REGION=ap-south-1
TABLE=FogRecover
aws dynamodb create-table --region "$REGION" --table-name "$TABLE" \
  --attribute-definitions AttributeName=PK,AttributeType=S AttributeName=SK,AttributeType=S \
  --key-schema AttributeName=PK,KeyType=HASH AttributeName=SK,KeyType=RANGE \
  --billing-mode PAY_PER_REQUEST
aws dynamodb wait table-exists --region "$REGION" --table-name "$TABLE"
```

## 2. Give the EC2 instance access

Create an IAM role for the EC2 use case and attach it through the instance profile. Replace the region, account ID, and table name in this role permission policy. The application uses conditional `Put` operations in transactions, including the state revision check and audit write. DynamoDB authorizes those operations through `dynamodb:PutItem`. [IAM permissions for DynamoDB transactions](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis-iam.html) · [Attach an IAM role to EC2](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/iam-roles-for-amazon-ec2.html)

In the console, open **IAM → Roles → Create role**, select **AWS service → EC2**, and create a role named `FogRecoverEc2Role`. Open the new role, choose **Add permissions → Create inline policy**, and use the JSON below with your copied table ARN. Select that role as the **IAM instance profile** when launching EC2.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Query"],
      "Resource": "arn:aws:dynamodb:ap-south-1:123456789012:table/FogRecover"
    }
  ]
}
```

Launch an x86-64 Ubuntu EC2 instance sized for concurrent Docker builds. In advanced details, enable the metadata endpoint, require IMDSv2, and set the response hop limit to 2 for the container. Allow SSH from the team's approved IP ranges. Install Docker Engine and the Compose plugin using Docker's Ubuntu package repository. [EC2 metadata options](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/configuring-IMDS-new-instances.html) · [Docker Engine on Ubuntu](https://docs.docker.com/engine/install/ubuntu/)

## 3. Run the stack

Transfer the deployment files or clone the team repository onto EC2 at `~/fogrecover`. For this Windows workspace, the following PowerShell commands package the files used by the two container builds. Replace the key path and public DNS name locally.

```powershell
$key = 'C:\path\to\your-ec2-key.pem'
$ec2 = 'ubuntu@your-ec2-public-dns'
$archive = Join-Path $env:TEMP 'fogrecover-deploy.tgz'
tar.exe -czf $archive --exclude=__pycache__ compose.yaml .dockerignore backend/Dockerfile backend/requirements.txt backend/app backend/scripts/init_dynamodb_local.py examples/counterexample.json frontend/Dockerfile frontend/index.html frontend/package.json frontend/package-lock.json frontend/tsconfig.json frontend/vite.config.ts frontend/src infrastructure/nginx.conf
scp.exe -i $key $archive "${ec2}:~/fogrecover-deploy.tgz"
ssh.exe -i $key $ec2
```

On EC2, unpack the files and create `.env` in the project directory. The AWS SDK obtains short-lived credentials from the instance role.

```bash
mkdir -p ~/fogrecover
tar -xzf ~/fogrecover-deploy.tgz -C ~/fogrecover
cd ~/fogrecover
```

```dotenv
REPOSITORY_MODE=dynamodb
AWS_REGION=ap-south-1
DYNAMODB_TABLE=FogRecover
APP_PORT=8080
```

```bash
sudo docker compose config --quiet
sudo docker compose up --build -d --wait
curl --fail http://127.0.0.1:8080/health
```

The health endpoint should return `"repository_mode":"dynamodb"` and `"status":"ok"`. It checks a strongly consistent read against the configured table. If it fails, check the Compose backend logs for the AWS error code, then verify the region, table, instance role and metadata options.

On your workstation, substitute the authorized EC2 address and open the tunnel. Set `-i` to your SSH key path if your SSH configuration requires it.

```bash
ssh.exe -i $key -N -L 127.0.0.1:8080:127.0.0.1:8080 $ec2
```

Open [localhost:8080](http://127.0.0.1:8080). For a public demo, configure a TLS reverse proxy, preserve the creation rate limit, and review access and spend before opening the service to the internet. Keep the app's port bound to loopback.

## 4. Verify persistence

Create a scenario in the dashboard, cancel the originals, generate and approve a plan, then cancel a replacement and approve a second plan. Keep the browser tab open. From `~/fogrecover` on EC2, run `sudo docker compose restart backend` and wait for `/health` before refreshing the dashboard. Confirm that the same scenario revision, approved bookings, and audit events are visible after restart.

From a workstation with the tunnel open, run the smoke script using the project's Python environment. It creates a separate scenario, performs both approvals, and pauses for the backend restart. After you restart, it uses the original token to check the scenario, both plans, audit history, and retry responses.

```bash
python backend/scripts/smoke.py --base-url http://127.0.0.1:8080 --expect-mode dynamodb --verify-restart
```

Live AWS verification requires the account and resources above.

When upgrading an existing installation to shared seats, build the backend and web images before replacing the running containers. Keep a backup of the previous images and source. The new backend reads pre-upgrade state and proposals. After the new backend writes shared-capacity state or version 2 proposals, use a forward fix if an issue arises. Restoring an older backend against the upgraded table can make those records unreadable.

## 5. Stop and clean up

`docker compose down` stops the demo containers. EC2 and DynamoDB are billed independently of Compose. When the demo is over, confirm retention needs, then review the EC2 instance, its EBS volumes and addresses, the dedicated DynamoDB table, and the instance role. Remove only resources the account owner has approved for cleanup. [EC2 pricing](https://aws.amazon.com/ec2/pricing/) · [DynamoDB pricing](https://aws.amazon.com/dynamodb/pricing/)

For the final demo, keep the FogRecover EC2 instance and its attached storage, the FogRecover DynamoDB table and its stream, and the `fogrecover-operator-alerts` stack. That stack owns the alert Lambda and stream trigger, EventBridge bus and rule, and SNS topic and policy. Keep the confirmed operator subscription and the stack's supporting IAM roles and policies. The Amazon S3 bucket created by SAM for deployment artifacts can be shared with other projects. Verify its contents and deployment references before cleaning it up. [SAM deployment options](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/sam-cli-command-reference-sam-deploy.html)

The temporary memory and DynamoDB Local test stacks run on the development machine. In AWS, check the deployment region for any separate test EC2 instance. Stop it after verifying its name, tags, and attached volumes. If you stop the main instance, the dashboard goes offline and its EBS volumes remain billable. Review unused public addresses and unattached disks separately before removing them. [EC2 instance lifecycle and charges](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-instance-lifecycle.html) · [Public IPv4 pricing](https://aws.amazon.com/vpc/pricing/)
