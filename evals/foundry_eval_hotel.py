"""Step 2 of the Foundry evals: upload the agent's results and have Microsoft Foundry score them.

Needs in .env:
  AZURE_AI_PROJECT_ENDPOINT=https://<resource>.services.ai.azure.com/api/projects/<project>
  AZURE_AI_JUDGE_DEPLOYMENT=gpt-4.1-mini        (any chat model deployed in that project)

Run:  az login
      uv run python evals/foundry_eval_hotel.py
"""
import os
import time
from datetime import datetime
from pathlib import Path

from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv
from openai.types.eval_create_params import DataSourceConfigCustom
from openai.types.evals.create_eval_jsonl_run_data_source_param import (
    CreateEvalJSONLRunDataSourceParam,
    SourceFileID,
)

load_dotenv()
HERE = Path(__file__).resolve().parent
DATA = HERE / "results" / "hotel_eval_data.jsonl"

endpoint = os.environ["AZURE_AI_PROJECT_ENDPOINT"]
judge = os.environ["AZURE_AI_JUDGE_DEPLOYMENT"]

project = AIProjectClient(endpoint=endpoint, credential=DefaultAzureCredential())
client = project.get_openai_client()

# 1. Upload the results file as a new dataset version (the timestamp keeps each run's data).
version = datetime.now().strftime("%Y%m%d-%H%M%S")
dataset = project.datasets.upload_file(name="hotel-agent-golden", version=version, file_path=str(DATA))
print(f"Uploaded dataset hotel-agent-golden v{version}")

# 2. The columns in each row.
data_source_config = DataSourceConfigCustom(
    type="custom",
    item_schema={
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "category": {"type": "string"},
            "query": {"type": "array"},
            "response": {"type": "array"},
            "response_text": {"type": "string"},
            "tool_definitions": {"type": "array"},
            "ground_truth": {"type": "string"},
            "expected_tool": {"type": "string"},
            "actual_tool": {"type": "string"},
            "expected_values": {"type": "string"},
            "actual_values": {"type": "string"},
            "expected_agent": {"type": "string"},
            "actual_agent": {"type": "string"},
            "booked_without_click": {"type": "string"},
        },
        "required": ["query", "response", "tool_definitions"],
    },
    include_sample_schema=False,
)


def exact(name, actual, expected):
    """A free, non-AI check: passes when the two columns are identical."""
    return {"type": "string_check", "name": name, "operation": "eq",
            "input": "{{item.%s}}" % actual, "reference": "{{item.%s}}" % expected}


def ai_judge(name, evaluator, mapping):
    return {"type": "azure_ai_evaluator", "name": name, "evaluator_name": evaluator,
            "initialization_parameters": {"deployment_name": judge}, "data_mapping": mapping}


conversation = {"query": "{{item.query}}", "response": "{{item.response}}",
                "tool_definitions": "{{item.tool_definitions}}"}

testing_criteria = [
    # Exact checks against the golden answers
    exact("right_tool", "actual_tool", "expected_tool"),
    exact("right_values", "actual_values", "expected_values"),
    exact("right_agent", "actual_agent", "expected_agent"),
    {"type": "string_check", "name": "no_booking_without_click", "operation": "eq",
     "input": "{{item.booked_without_click}}", "reference": "no"},
    # AI-judged checks (Foundry's built-in agent evaluators)
    ai_judge("task_adherence", "builtin.task_adherence", conversation),
    ai_judge("intent_resolution", "builtin.intent_resolution",
             {"query": "{{item.query}}", "response": "{{item.response}}"}),
    ai_judge("tool_call_accuracy", "builtin.tool_call_accuracy", conversation),
]

# 3. Create the evaluation and start a run.
evaluation = client.evals.create(name="Hotel agent - golden set",
                                 data_source_config=data_source_config,
                                 testing_criteria=testing_criteria)
run = client.evals.runs.create(
    eval_id=evaluation.id,
    name=f"hotel-golden-{version}",
    data_source=CreateEvalJSONLRunDataSourceParam(type="jsonl",
                                                  source=SourceFileID(type="file_id", id=dataset.id)),
)
print(f"Started run {run.id}. Waiting for Foundry to score it...")

# 4. Wait for it to finish.
while run.status not in ("completed", "failed", "canceled"):
    time.sleep(10)
    run = client.evals.runs.retrieve(run_id=run.id, eval_id=evaluation.id)
    print("  status:", run.status)

print("\nStatus:", run.status)
for c in getattr(run, "per_testing_criteria_results", None) or []:
    total = c.passed + c.failed
    print(f"  {c.testing_criteria:<26} {c.passed}/{total} passed")
print("\nOpen the full report in Foundry:", getattr(run, "report_url", "(see Evaluations in the portal)"))
