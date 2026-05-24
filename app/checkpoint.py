"""DynamoDB checkpoint saver for LangGraph.

Single-table layout:
  PK = thread_id (submission_id)
  SK = "CKPT#<checkpoint_id>"  for checkpoints
  SK = "WRITE#<checkpoint_id>#<task_id>#<idx>"  for pending writes
  SK = "META"  for submission status row used by API reads
"""
from __future__ import annotations

import base64
import os
import time
from typing import Any, AsyncIterator, Iterator, Optional, Sequence

import boto3
from boto3.dynamodb.conditions import Key
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    ChannelVersions,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

TABLE_NAME = os.environ.get("DDB_TABLE", "uw-agent-state")


def _now() -> int:
    return int(time.time())


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _unb64(s: str) -> bytes:
    return base64.b64decode(s.encode("ascii"))


class DynamoDBSaver(BaseCheckpointSaver):
    """Synchronous LangGraph checkpointer backed by a single DDB table."""

    def __init__(self, table_name: str = TABLE_NAME, ddb_resource=None):
        super().__init__(serde=JsonPlusSerializer())
        self.table_name = table_name
        self._ddb = ddb_resource or boto3.resource("dynamodb")
        self._table = self._ddb.Table(table_name)

    # ---------- helpers ----------

    def _ckpt_sk(self, checkpoint_id: str) -> str:
        return f"CKPT#{checkpoint_id}"

    def _write_sk(self, checkpoint_id: str, task_id: str, idx: int) -> str:
        return f"WRITE#{checkpoint_id}#{task_id}#{idx:06d}"

    def _latest(self, thread_id: str) -> Optional[dict]:
        resp = self._table.query(
            KeyConditionExpression=Key("PK").eq(thread_id)
            & Key("SK").begins_with("CKPT#"),
            ScanIndexForward=False,
            Limit=1,
        )
        items = resp.get("Items", [])
        return items[0] if items else None

    # ---------- BaseCheckpointSaver API ----------

    def put(
        self,
        config: dict,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> dict:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_id = checkpoint["id"]
        parent_id = config["configurable"].get("checkpoint_id")

        ctype, cdata = self.serde.dumps_typed(checkpoint)
        mtype, mdata = self.serde.dumps_typed(metadata)

        self._table.put_item(
            Item={
                "PK": thread_id,
                "SK": self._ckpt_sk(checkpoint_id),
                "thread_id": thread_id,
                "checkpoint_id": checkpoint_id,
                "parent_checkpoint_id": parent_id,
                "ckpt_type": ctype,
                "ckpt_data": _b64(cdata),
                "meta_type": mtype,
                "meta_data": _b64(mdata),
                "updated_at": _now(),
            }
        )
        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": config["configurable"].get("checkpoint_ns", ""),
                "checkpoint_id": checkpoint_id,
            }
        }

    def put_writes(
        self,
        config: dict,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_id = config["configurable"]["checkpoint_id"]
        with self._table.batch_writer() as batch:
            for idx, (channel, value) in enumerate(writes):
                vtype, vdata = self.serde.dumps_typed(value)
                batch.put_item(
                    Item={
                        "PK": thread_id,
                        "SK": self._write_sk(checkpoint_id, task_id, idx),
                        "channel": channel,
                        "value_type": vtype,
                        "value_data": _b64(vdata),
                        "task_id": task_id,
                        "task_path": task_path,
                        "updated_at": _now(),
                    }
                )

    def get_tuple(self, config: dict) -> Optional[CheckpointTuple]:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_id = config["configurable"].get("checkpoint_id")

        if checkpoint_id:
            resp = self._table.get_item(
                Key={"PK": thread_id, "SK": self._ckpt_sk(checkpoint_id)}
            )
            item = resp.get("Item")
        else:
            item = self._latest(thread_id)

        if not item:
            return None

        checkpoint = self.serde.loads_typed((item["ckpt_type"], _unb64(item["ckpt_data"])))
        metadata = self.serde.loads_typed((item["meta_type"], _unb64(item["meta_data"])))

        # Load pending writes for this checkpoint.
        cid = item["checkpoint_id"]
        wresp = self._table.query(
            KeyConditionExpression=Key("PK").eq(thread_id)
            & Key("SK").begins_with(f"WRITE#{cid}#"),
        )
        pending_writes = [
            (
                w["task_id"],
                w["channel"],
                self.serde.loads_typed((w["value_type"], _unb64(w["value_data"]))),
            )
            for w in wresp.get("Items", [])
        ]

        parent_config = None
        if item.get("parent_checkpoint_id"):
            parent_config = {
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_id": item["parent_checkpoint_id"],
                }
            }

        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_id": cid,
                }
            },
            checkpoint=checkpoint,
            metadata=metadata,
            parent_config=parent_config,
            pending_writes=pending_writes,
        )

    def list(
        self,
        config: Optional[dict],
        *,
        filter: Optional[dict] = None,
        before: Optional[dict] = None,
        limit: Optional[int] = None,
    ) -> Iterator[CheckpointTuple]:
        if not config:
            return iter([])
        thread_id = config["configurable"]["thread_id"]
        kwargs = {
            "KeyConditionExpression": Key("PK").eq(thread_id)
            & Key("SK").begins_with("CKPT#"),
            "ScanIndexForward": False,
        }
        if limit:
            kwargs["Limit"] = limit
        resp = self._table.query(**kwargs)
        results = []
        for item in resp.get("Items", []):
            checkpoint = self.serde.loads_typed(
                (item["ckpt_type"], _unb64(item["ckpt_data"]))
            )
            metadata = self.serde.loads_typed(
                (item["meta_type"], _unb64(item["meta_data"]))
            )
            results.append(
                CheckpointTuple(
                    config={
                        "configurable": {
                            "thread_id": thread_id,
                            "checkpoint_id": item["checkpoint_id"],
                        }
                    },
                    checkpoint=checkpoint,
                    metadata=metadata,
                    parent_config=None,
                    pending_writes=[],
                )
            )
        return iter(results)

    # ---------- status row for API reads ----------

    def write_status(self, thread_id: str, status: str, payload: Optional[dict] = None) -> None:
        item = {
            "PK": thread_id,
            "SK": "META",
            "status": status,
            "updated_at": _now(),
        }
        if payload is not None:
            item["payload"] = payload
        self._table.put_item(Item=item)

    def read_status(self, thread_id: str) -> Optional[dict]:
        resp = self._table.get_item(Key={"PK": thread_id, "SK": "META"})
        return resp.get("Item")
