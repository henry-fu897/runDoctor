from pathlib import Path

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    aws_cloudwatch as cloudwatch,
    aws_dynamodb as dynamodb,
    aws_ecr_assets as ecr_assets,
    aws_events as events,
    aws_events_targets as targets,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_s3 as s3,
    aws_sqs as sqs,
    aws_stepfunctions as sfn,
    aws_stepfunctions_tasks as tasks,
)
from constructs import Construct

# from aws_cdk import (
#     # Duration,
#     Stack,
#     # aws_sqs as sqs,
# )
# from constructs import Construct

REPO_ROOT = Path(__file__).resolve().parents[2]  # the folder that holds the Dockerfile

class InfraStack(Stack):

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # The code that defines your stack goes here

        # example resource
        # queue = sqs.Queue(
        #     self, "InfraQueue",
        #     visibility_timeout=Duration.seconds(300),
        # )

        # 1. S3 bucket: private, removed together with the stack
        bucket = s3.Bucket(
            self,
            "CanaryBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
        )

        # 2. DynamoDB table: provisioned capacity, the mode the free allowance covers
        table = dynamodb.Table(
            self,
            "CanaryTable",
            partition_key=dynamodb.Attribute(name="pk", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PROVISIONED,
            read_capacity=1,
            write_capacity=1,
            removal_policy=RemovalPolicy.DESTROY,
        )

        # 3. Lambda function from a container image (CDK builds it and pushes it to ECR)
        log_group = logs.LogGroup(
            self,
            "CanaryLogs",
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=RemovalPolicy.DESTROY,
        )
        fn = lambda_.DockerImageFunction(
            self,
            "CanaryFunction",
            code=lambda_.DockerImageCode.from_image_asset(
                str(REPO_ROOT),
                platform=ecr_assets.Platform.LINUX_AMD64,
            ),
            architecture=lambda_.Architecture.X86_64,
            timeout=Duration.seconds(10),
            memory_size=256,
            log_group=log_group,
            environment={
                "BUCKET_NAME": bucket.bucket_name,
                "TABLE_NAME": table.table_name,
            },
        )
        bucket.grant_put(fn)
        table.grant_write_data(fn)

        # 4. Function URL: only callers signed in to this AWS account may call it
        url = fn.add_function_url(auth_type=lambda_.FunctionUrlAuthType.AWS_IAM)

        # 5. Step Functions state machine with one task
        call_canary = tasks.LambdaInvoke(
            self,
            "CallCanary",
            lambda_function=fn,
            payload_response_only=True,
        )
        machine = sfn.StateMachine(
            self,
            "CanaryMachine",
            definition_body=sfn.DefinitionBody.from_chainable(call_canary),
            timeout=Duration.minutes(1),
        )

        # 6. SQS queue with a dead-letter queue behind it
        dlq = sqs.Queue(self, "CanaryDlq")
        queue = sqs.Queue(
            self,
            "CanaryQueue",
            dead_letter_queue=sqs.DeadLetterQueue(queue=dlq, max_receive_count=3),
        )

        # 7. EventBridge rule: status changes of this state machine go to the queue
        events.Rule(
            self,
            "CanaryStatusRule",
            event_pattern=events.EventPattern(
                source=["aws.states"],
                detail_type=["Step Functions Execution Status Change"],
                detail={"stateMachineArn": [machine.state_machine_arn]},
            ),
            targets=[targets.SqsQueue(queue)],
        )
        
        # 8. CloudWatch alarm: fires when the dead-letter queue holds a message
        cloudwatch.Alarm(
            self,
            "CanaryDlqAlarm",
            metric=dlq.metric_approximate_number_of_messages_visible(period=Duration.minutes(5)),
            threshold=1,
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )

        # Values the checks need; `cdk deploy` prints them
        CfnOutput(self, "BucketName", value=bucket.bucket_name)
        CfnOutput(self, "TableName", value=table.table_name)
        CfnOutput(self, "MachineArn", value=machine.state_machine_arn)
        CfnOutput(self, "QueueUrl", value=queue.queue_url)
        CfnOutput(self, "FunctionUrl", value=url.url)

        
