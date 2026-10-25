import os
from dotenv import load_dotenv
from azure.identity import AzureCliCredential
from agent_framework.foundry import FoundryChatClient

load_dotenv()

def getfoundryclient ():
    return FoundryChatClient(
                project_endpoint=os.environ["AZURE_PROJECT_ENDPOINT"],
                model=os.environ["AZURE_OPENAI_DEPLOYMENT_NAME"],
                credential=AzureCliCredential(),
            )