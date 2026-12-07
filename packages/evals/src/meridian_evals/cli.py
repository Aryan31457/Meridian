from __future__ import annotations

import json
import sys

import httpx
import typer

app = typer.Typer(help="Meridian CI Evaluation Gate CLI")


@app.command()
def gate(
    control_plane_url: str = typer.Option("http://localhost:8001", envvar="MERIDIAN_CP_URL"),
    admin_token: str = typer.Option("meridian-dev-admin-token", envvar="MERIDIAN_ADMIN_TOKEN"),
    project_id: str = typer.Option(...),
    dataset_id: str = typer.Option(...),
    model: str = typer.Option("fast"),
    prompt_ref: str = typer.Option(""),
    evaluators: str = typer.Option("exact_match,similarity"),
    min_score: float = typer.Option(0.8),
    baseline_run_id: str = typer.Option(""),
    max_regression: float = typer.Option(0.05),
) -> None:
    """Trigger an eval run and fail with exit code 1 if quality falls below threshold."""
    headers = {"X-Meridian-Admin-Token": admin_token}
    target = {"model": model}
    if prompt_ref:
        target["prompt_ref"] = prompt_ref

    with httpx.Client(timeout=60.0) as client:
        run_resp = client.post(
            f"{control_plane_url.rstrip('/')}/eval/v1/runs",
            headers=headers,
            json={
                "project_id": project_id,
                "dataset_id": dataset_id,
                "target": target,
                "evaluators": [e.strip() for e in evaluators.split(",") if e.strip()],
            },
        )
        run_resp.raise_for_status()
        run_data = run_resp.json()

        gate_payload: dict[str, object] = {
            "run_id": run_data["id"],
            "min_score": min_score,
            "max_regression": max_regression,
        }
        if baseline_run_id:
            gate_payload["baseline_run_id"] = baseline_run_id

        gate_resp = client.post(
            f"{control_plane_url.rstrip('/')}/eval/v1/gate",
            headers=headers,
            json=gate_payload,
        )
        gate_resp.raise_for_status()
        result = gate_resp.json()

    typer.echo(json.dumps(result, indent=2))
    if not result.get("passed"):
        sys.exit(1)
