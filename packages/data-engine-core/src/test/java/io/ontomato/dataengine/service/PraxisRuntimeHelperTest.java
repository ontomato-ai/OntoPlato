package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;

class PraxisRuntimeHelperTest {
  @Test
  void helpersUseTheServerInjectedPraxisUrlAndLocalCallbackToken() throws Exception {
    Path workspace = Files.createTempDirectory("praxis-runtime-helper");
    try (InputStream helper = getClass().getResourceAsStream("/python/query_runtime.py")) {
      assertNotNull(helper);
      Files.copy(helper, workspace.resolve("query_runtime.py"));
    }
    Files.writeString(workspace.resolve("helper_test.py"), """
        import json
        import os
        import sys
        import types
        from pathlib import Path

        sys.modules["requests"] = types.ModuleType("requests")
        import query_runtime as q

        q.identity = {"loginCode": "xg.pangchao", "domainId": "domain-1"}
        calls = []

        class Response:
            ok = True
            status_code = 200
            text = "{}"

            def json(self):
                return {
                    "id": "run-1",
                    "status": "waiting",
                    "workItems": [
                        {"id": "item-1", "status": "assigned", "actor": "xg.pangchao"},
                        {"id": "item-2", "status": "completed", "actor": "xg.chencong"},
                    ],
                }

        def request(method, url, params=None, json=None, headers=None, **kwargs):
            calls.append({
                "method": method,
                "url": url,
                "params": params,
                "body": json,
                "headers": headers,
            })
            return Response()

        q.requests.request = request
        knowledge_calls = []

        def post(url, params=None, files=None, data=None, headers=None, json=None, **kwargs):
            call = {
                "url": url, "params": params, "body": json, "headers": headers, "options": kwargs,
            }
            if files:
                call.update(filename=files["files"][0], bytes=files["files"][1].read(), metadata=data["metadata"])
            knowledge_calls.append(call)
            return Response()

        q.requests.post = post
        staged = Path("_uploads/document_file/requirements.pdf")
        staged.parent.mkdir(parents=True)
        staged.write_bytes(b"document-bytes")
        q.knowledge_upload(
            str(staged), {"space_id": "space-1", "title": "Requirements"},
            "stable-upload-id", wait=True,
        )
        assert knowledge_calls[0]["url"] == "http://workbench:3000/api/episteme/upload"
        assert knowledge_calls[0]["params"] == {"wait": "true"}
        assert knowledge_calls[0]["filename"] == "requirements.pdf"
        assert knowledge_calls[0]["bytes"] == b"document-bytes"
        assert json.loads(knowledge_calls[0]["metadata"]) == {"space_id": "space-1", "title": "Requirements"}
        assert knowledge_calls[0]["headers"]["tk"] == "local-callback-token"
        assert knowledge_calls[0]["headers"]["Idempotency-Key"] == "stable-upload-id"
        q.knowledge_bind_attribute("Customer", "customer-1", "profile", "doc-1", "space-1")
        q.knowledge_append_attribute(
            "Customer", "customer-1", "profile", "Follow-up", "Called about renewal.",
            "stable-append-id", wait=True,
        )
        assert knowledge_calls[1]["url"] == "http://workbench:3000/api/episteme/attribute-documents/bind"
        assert knowledge_calls[1]["params"] is None
        assert knowledge_calls[1]["body"] == {
            "class_name": "Customer", "object_id": "customer-1", "attribute_name": "profile",
            "document_id": "doc-1", "space_id": "space-1",
        }
        assert knowledge_calls[2]["url"] == "http://workbench:3000/api/episteme/attribute-documents/append"
        assert knowledge_calls[2]["params"] == {"wait": "true"}
        assert knowledge_calls[2]["body"] == {
            "class_name": "Customer", "object_id": "customer-1", "attribute_name": "profile",
            "section_title": "Follow-up", "content": "Called about renewal.",
        }
        assert knowledge_calls[2]["headers"]["Idempotency-Key"] == "stable-append-id"
        assert knowledge_calls[2]["options"] == {"timeout": 120, "allow_redirects": False}
        run = q.praxis_start_run(
            "campus_midterm_check_v1",
            inputs={"s1": {"task_id": "task-1"}},
            assignments={"s1": "xg.chencong", "s2": "xg.pangchao"},
            auto=False,
            variables={"campaign": "2026-basic-info"},
            items=[{"id": "employee-1", "owner": "staff01"}],
            outcomes=[{"id": "outcome-1", "owner": "staff01"}],
        )
        q.praxis_assign_step("step-1", "xg.chencong")
        q.praxis_decide_step("step-1", "approve", "ok")
        q.praxis_list_runs(
            status="waiting",
            limit=2,
            target_class="school_task",
            target_id="task-1",
        )
        q.praxis_subjects("DEPT_LEADER")
        q.praxis_assign_step("step-1", None)
        q.praxis_list_work_items("run-1", "assigned")
        q.praxis_get_work_item("run-1", "item-1")
        q.praxis_assign_work_item("run-1", "item-1", "xg.pangchao")
        q.praxis_decide_work_item("run-1", "item-1", "approve", "ok")
        q.praxis_answer_work_item("run-1", "item-1", "answered", 1)
        try:
            q.praxis_list_runs(target_class="school_task")
            raise AssertionError("one-sided target filter must fail")
        except ValueError:
            pass

        assert run["id"] == "run-1"
        assert calls[0]["method"] == "POST"
        assert calls[0]["url"] == "http://workbench:3000/api/praxis/runs"
        assert calls[0]["headers"]["tk"] == "caller-token"
        assert "Authorization" not in calls[0]["headers"]
        assert "X-API-Key" not in calls[0]["headers"]
        assert calls[0]["headers"]["x-ontomato-domain-id"] == "domain-1"
        assert calls[0]["body"]["requester"] == "xg.pangchao"
        assert calls[0]["body"]["assignments"]["s2"] == "xg.pangchao"
        assert calls[0]["body"]["variables"] == {"campaign": "2026-basic-info"}
        assert calls[0]["body"]["items"] == [{"id": "employee-1", "owner": "staff01"}]
        assert calls[0]["body"]["outcomes"] == [{"id": "outcome-1", "owner": "staff01"}]
        assert calls[1]["body"]["assignedBy"] == "xg.pangchao"
        assert calls[2]["body"]["decider"] == "xg.pangchao"
        assert calls[2]["body"]["verdict"] == "approve"
        assert calls[3]["params"] == {
            "status": "waiting",
            "limit": 2,
            "targetClass": "school_task",
            "targetId": "task-1",
        }
        assert calls[4]["params"] == {"role": "DEPT_LEADER"}
        assert calls[5]["body"]["principal"] is None
        assert calls[6]["url"].endswith("/runs/run-1")
        assert calls[7]["url"].endswith("/runs/run-1")
        assert calls[8]["url"].endswith("/runs/run-1/work-items/item-1/assign")
        assert calls[8]["body"]["principal"] == "xg.pangchao"
        assert calls[9]["url"].endswith("/runs/run-1/work-items/item-1/decide")
        assert calls[9]["body"]["verdict"] == "approve"
        assert calls[10]["url"].endswith("/runs/run-1/work-items/item-1/answer")
        assert calls[10]["body"] == {"message": "answered", "selectedOption": 1}

        os.environ.pop("ONTOMATO_CALLER_TK")
        try:
            q.praxis_list_runs()
            raise AssertionError("missing caller credential must fail")
        except RuntimeError as error:
            assert "caller credential" in str(error)
        print("ok")
        """, StandardCharsets.UTF_8);

    var builder = new ProcessBuilder("python3", "helper_test.py")
        .directory(workspace.toFile())
        .redirectErrorStream(true);
    var environment = builder.environment();
    environment.put("ONTOMATO_ONTOLOGY_URL", "http://ontology");
    environment.put("ONTOMATO_TK", "query-token");
    environment.put("ONTOMATO_PRAXIS_URL", "http://workbench:3000/api/praxis");
    environment.put("ONTOMATO_CALLER_TK", "caller-token");
    environment.put("ONTOMATO_KNOWLEDGE_URL", "http://workbench:3000/api/episteme");
    environment.put("ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN", "local-callback-token");
    Process process = builder.start();
    process.getOutputStream().close();

    assertTrue(process.waitFor(20, TimeUnit.SECONDS), "Python helper test timed out");
    String output = new String(process.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
    assertEquals(0, process.exitValue(), output);
  }
}
