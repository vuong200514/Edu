"""
Standalone MCP Streamable HTTP Endpoint (`/mcp` — JSON-RPC 2.0) — All-in-ClickHouse v5 Middleware.
Exposes scoped Zero-Identity MCP Tools (0% `user_id` or `school_id` identity args, 0% `psycopg2`, 0% Python regex!):
  0. `describe_data(...)`           — Authorized schema and named definitions
  1. `get_my_scope()`               — Compact Coarsest-Ancestor & Atomic Assignment Tree (`mcp_auth_reader`)
  2. `find_entities(keyword)`       — ClickHouse 25.8 C++ SIMD Fuzzy/Typo/Collision & Curriculum-Bound Search
  3. `query_data(sql, explanation)` — `sqlglot` AST + `semantic_registry.yaml` + View Rewriter + Dual-Branch 200/50
  4. `search_knowledge_rag(...)`    — ClickHouse 25.8 Pre-Top-K ACL + HNSW Vector & Lexical RRF + 6-Tier Policy Override
  5. `search_documents(query)`      — Current authorized internal documents

ARCHITECTURAL INVARIANT: This module NEVER imports `psycopg2` and NEVER uses Python regex for entity search!
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any


from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from backend.analytics_engine import engine
from backend.chat_host.knowledge import SEARCH_DOCUMENTS, bind_documents
from backend.config import SCHOOL_SESSION
from backend.mcp_middleware.ast_firewall import parse_and_validate_sql
from backend.mcp_middleware.auth_header import (
    ImmutableExecutionScope,
    MiddlewareError,
    authenticate_and_load_scope,
    bind_execution_scope,
    get_current_scope,
)
from backend.mcp_middleware.registry import authorized_tables, describe_data, has_school_context
from backend.mcp_middleware.executor import (
    apply_egress_pii_dlp,
    apply_spotlighting_and_preview_split,
    execute_rewritten_query,
    get_cache_stats,
    record_audit_event,
)
from backend.mcp_middleware.definitions import explain
from backend.mcp_middleware.view_rewriter import intersect_and_rewrite_ast
from backend.rag_embeddings import compute_semantic_embedding_64d, fold_vietnamese_ascii

router = APIRouter(tags=["MCP Policy & Query Middleware (All-in-ClickHouse v5)"])

MCP_TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "describe_data",
        "description": (
            "Call with {} to list all authorized tables, summaries and definition labels. "
            "Choose exact names in tables for full columns, meanings, units and possible join keys. "
            "Check key uniqueness and grain before joining. Use definitions for named rules, "
            "optionally scoped to the selected tables."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tables": {"type": "array", "items": {"type": "string"}},
                "definitions": {"type": "array", "items": {"type": "string"}},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_my_scope",
        "description": "Fetch full RBAC org tree (only if missing from pre-loaded scope).",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "find_entities",
        "description": "Fuzzy ClickHouse search for students/classes/subjects/schools within the authorized scope.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string"},
                "queries": {"type": "array", "items": {"type": "string"}},
                "entity_type": {"type": "string", "description": "all|school|program|classroom|moving_group|subject|student"},
                "school_id": {"type": "integer"},
                "edu_level_code": {"type": "string", "description": "MN|TH|THCS|THPT|DH|SDH"},
                "program_id": {"type": "integer"},
                "grade_level_num": {"type": "integer"},
                "classroom_id": {"type": "integer"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "query_data",
        "description": "ClickHouse SELECT/WITH/JOIN on permitted virtual tables only. No SELECT *, DDL or DML.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "explanation": {"type": "string", "description": "First, one brief Vietnamese action with scope and criterion. No SQL or private reasoning."},
                "sql": {"type": "string", "description": "ClickHouse SELECT/WITH/JOIN (ASCII aliases)."},
                "preview_rows": {
                    "type": "integer", "minimum": 0,
                    "description": "Optional model sample limit. Omit by default. Zero hides rows from you only, not from the selectable table.",
                },
                "column_labels": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": "SQL column/alias -> Vietnamese UI header with full diacritics, such as so_lop -> Số lớp. Label every alias you create.",
                },
            },
            "required": ["sql"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_knowledge_rag",
        "description": "Search 6-tier academic regulations & minutes (school/program overrides national).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "target_school_id": {"type": "integer"},
                "target_edu_level": {"type": "string", "description": "MN|TH|THCS|THPT|DH"},
                "target_program_id": {"type": "integer"},
                "include_overridden": {"type": "boolean"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    SEARCH_DOCUMENTS,
]

def tools_for_tables(tables: list[str], *, documents_enabled: bool = False) -> list[dict[str, Any]]:
    if has_school_context(tables):
        return [tool for tool in MCP_TOOLS_SPEC if documents_enabled or tool['name'] != 'search_documents']
    return [tool for tool in MCP_TOOLS_SPEC if tool["name"] in {"describe_data", "query_data"}]


FORBIDDEN_IDENTITY_ARGS = {
    "user_id", "uid", "account_id", "sso_subject", "tenant_id", "role_code", "is_admin", "is_legacy_admin_flag",
}

def run_simd_entity_grounding(
    scope: ImmutableExecutionScope,
    arguments: str | dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    100% Dynamic ClickHouse 25.8 C++ SIMD + Corpus IDF Hierarchical Entity Resolver:
      - ZERO Python regex, ZERO hardcoded school/campus/program lists, ZERO hardcoded stopword hacks!
      - Supports clean batch `queries` extracted by LLM + hierarchical subtree narrowing
        (`school_id`, `edu_level_code`, `program_id`, `grade_level_num`, `classroom_id`).
      - Builds `hierarchy_tree_rollup` dynamically along `Trường > Bậc > Hệ/Khoa > Khối/Năm > Lớp`.
    """
    t0 = time.perf_counter()
    if isinstance(arguments, str):
        arg_dict: dict[str, Any] = {"keyword": arguments}
    else:
        arg_dict = dict(arguments or {})

    raw_kw = str(arg_dict.get("keyword") or "").strip()
    raw_list = [str(x).strip() for x in (arg_dict.get("queries") or []) if str(x).strip()]
    search_terms: list[str] = list(dict.fromkeys(([raw_kw] if raw_kw else []) + raw_list))[:3]

    etype_filter = str(arg_dict.get("entity_type") or "all").strip().lower()
    if etype_filter not in ("all", "school", "program", "classroom", "moving_group", "subject", "student"):
        etype_filter = "all"

    req_sid = int(arg_dict.get("school_id") or 0)
    if req_sid > 0:
        eff_school_ids = [req_sid] if req_sid in scope.active_school_ids else []
    else:
        eff_school_ids = list(scope.active_school_ids)

    raw_edu_lvl = str(arg_dict.get("edu_level_code") or "").strip().upper()
    edu_lvl = "" if raw_edu_lvl in ("", "ALL", "*") else "".join(ch for ch in raw_edu_lvl if ch.isalnum() or ch == "_")[:16]
    prog_id = int(arg_dict.get("program_id") or 0)
    grade_num = int(arg_dict["grade_level_num"]) if arg_dict.get("grade_level_num") is not None else -999
    cls_id = int(arg_dict.get("classroom_id") or 0)

    has_hier_filter = any([req_sid > 0, bool(edu_lvl), prog_id > 0, grade_num != -999, cls_id > 0])
    if not search_terms:
        if not has_hier_filter:
            raise MiddlewareError(
                "Cần truyền ít nhất `keyword`/`queries` hoặc một bộ lọc nhánh cây phân cấp (`school_id`, `edu_level_code`, `program_id`, `grade_level_num`, `classroom_id`).",
                stage="STEP_2_VALIDATION",
                http_status=400,
            )
        search_terms = [""]

    cat_sql = (
        "SELECT entity_type, school_id, school_name, edu_level_code, grade_level_num, grade_label_raw, "
        "program_id, program_name, entity_id_int, entity_id_uuid, code_raw, canonical_name, active_class_ids, "
        "is_in_user_scope, simd_score "
        "FROM ai_mcp.v_search_catalog_simd("
        "p_school_ids = {sids:Array(UInt32)}, p_year_id = {yr:UInt32}, "
        "p_query = {q:String}, p_entity_type = {etype:String}, p_edu_level = {elvl:String}, "
        "p_program_id = {pid:UInt32}, p_grade_num = {gnum:Int16}, p_classroom_id = {cid:UInt32})"
    )
    stu_sql = (
        "SELECT school_id, school_name, edu_level_code, grade_level_num, grade_label_raw, program_id, program_name, "
        "classroom_id, classroom_name, student_id, student_code, student_display_tag, student_name, "
        "exact_word_hits, typo_word_hits, given_name_matched, simd_score "
        "FROM ai_mcp.v_search_students_simd("
        "p_school_ids = {sids:Array(UInt32)}, p_year_id = {yr:UInt32}, "
        "p_query = {q:String}, p_edu_level = {elvl:String}, p_program_id = {pid:UInt32}, "
        "p_grade_num = {gnum:Int16}, p_classroom_id = {cid:UInt32})"
    )

    cat_merged: dict[tuple[str, str], dict[str, Any]] = {}
    stu_merged: dict[int, dict[str, Any]] = {}

    tasks: list[tuple[str, str, dict[str, Any]]] = []
    for term in search_terms:
        base_params = {
            "sids": eff_school_ids if eff_school_ids else [0],
            "yr": int(scope.school_year_id),
            "q": term,
            "etype": "" if etype_filter in ("all", "student") else etype_filter,
            "elvl": edu_lvl,
            "pid": prog_id,
            "gnum": grade_num,
            "cid": cls_id,
        }
        if etype_filter != "student":
            tasks.append(("cat", cat_sql, {**base_params, "sids": list(scope.active_school_ids)}))
        if etype_filter in ("all", "student") and eff_school_ids:
            tasks.append(("stu", stu_sql, base_params))

    def _run_task(item: tuple[str, str, dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
        kind, q_sql, q_params = item
        return kind, engine.execute_as_query_runner(q_sql, q_params, scope=scope)["rows"]

    if len(tasks) > 1:
        with ThreadPoolExecutor(max_workers=min(6, len(tasks))) as pool:
            task_results = list(pool.map(_run_task, tasks))
    else:
        task_results = [_run_task(t) for t in tasks]

    for kind, rows_out in task_results:
        if kind == "cat":
            for r in rows_out:
                if req_sid > 0 and r["entity_type"] in ("classroom", "moving_group", "school") and int(r["school_id"]) not in (0, req_sid):
                    continue
                k = (str(r["entity_type"]), f"{r['entity_id_int']}:{r['entity_id_uuid']}:{r['canonical_name']}")
                if k not in cat_merged or float(r["simd_score"]) > float(cat_merged[k]["simd_score"]):
                    cat_merged[k] = r
        else:
            for s in rows_out:
                sid_int = int(s["student_id"])
                if sid_int not in stu_merged or float(s["simd_score"]) > float(stu_merged[sid_int]["simd_score"]):
                    stu_merged[sid_int] = s

    cat_rows = sorted(cat_merged.values(), key=lambda x: (-int(x.get("is_in_user_scope", 1)), -float(x["simd_score"]), str(x["canonical_name"])))
    stu_rows = sorted(stu_merged.values(), key=lambda x: (-float(x["simd_score"]), int(x["school_id"]), str(x["classroom_name"]), int(x["student_id"])))

    schools_found: list[dict[str, Any]] = []
    out_of_scope_schools: list[dict[str, Any]] = []
    programs_found: list[dict[str, Any]] = []
    classrooms_found: list[dict[str, Any]] = []
    moving_found: list[dict[str, Any]] = []
    raw_subjects: list[dict[str, Any]] = []

    if req_sid > 0 and req_sid not in scope.active_school_ids:
        out_of_scope_schools.append({"school_id": req_sid, "school_name": f"school_id={req_sid}"})

    for r in cat_rows:
        etype = r["entity_type"]
        if etype == "school":
            if int(r.get("is_in_user_scope", 0)) == 1:
                schools_found.append({
                    "school_id": int(r["school_id"]),
                    "school_name": r["canonical_name"],
                    "campus_code": r["code_raw"],
                    "simd_score": r["simd_score"],
                })
            elif float(r["simd_score"]) >= 48.0:
                out_of_scope_schools.append({
                    "school_id": int(r["school_id"]),
                    "school_name": r["canonical_name"],
                })
        elif etype == "program":
            programs_found.append({
                "program_id": int(r["program_id"] or r["entity_id_int"]),
                "program_name": r["canonical_name"],
                "program_code": r["code_raw"],
                "simd_score": r["simd_score"],
            })
        elif etype == "classroom":
            classrooms_found.append({
                "classroom_id": int(r["entity_id_int"]),
                "classroom_name": r["canonical_name"],
                "classroom_code": r["code_raw"],
                "school_id": int(r["school_id"]),
                "school_name": r["school_name"],
                "edu_level_code": r["edu_level_code"],
                "grade_level_num": int(r["grade_level_num"]),
                "grade_label_raw": r["grade_label_raw"],
                "program_id": int(r["program_id"]),
                "program_name": r["program_name"],
                "simd_score": r["simd_score"],
            })
        elif etype == "moving_group":
            moving_found.append({
                "moving_group_id": r["entity_id_uuid"],
                "moving_group_name": r["canonical_name"],
                "code": r["code_raw"],
                "school_id": int(r["school_id"]),
                "simd_score": r["simd_score"],
            })
        elif etype == "subject":
            raw_subjects.append(r)

    # Hierarchical narrowing of matched students when query ALSO matched a specific school or classroom
    students_all = stu_rows
    matched_school_ids = {int(sc["school_id"]) for sc in schools_found if float(sc["simd_score"]) >= 50.0}
    if req_sid == 0 and matched_school_ids and students_all:
        in_school = [s for s in students_all if int(s["school_id"]) in matched_school_ids]
        if in_school:
            students_all = in_school

    top_class_ids: set[int] = {cls_id} if cls_id > 0 else set()
    if not top_class_ids and classrooms_found and float(classrooms_found[0]["simd_score"]) >= 55.0:
        best_cscore = float(classrooms_found[0]["simd_score"])
        top_class_ids = {
            int(c["classroom_id"])
            for c in classrooms_found
            if float(c["simd_score"]) >= best_cscore - 12.0
        }

    if top_class_ids and students_all:
        in_class = [s for s in students_all if int(s["classroom_id"]) in top_class_ids]
        if in_class:
            students_all = in_class

    partial_name_matches: list[dict[str, Any]] = []
    if students_all:
        is_single_token = all(len(t.split()) <= 1 for t in search_terms if t)
        if search_terms == [""]:
            students_filtered = students_all[:15]
        elif is_single_token:
            primary_hits = [s for s in students_all if int(s.get("given_name_matched") or 0) == 1]
            secondary_hits = [s for s in students_all if int(s.get("given_name_matched") or 0) == 0]
            if primary_hits:
                best_p = float(primary_hits[0]["simd_score"])
                p_gate = max(42.0, best_p - 18.0)
                students_filtered = [s for s in primary_hits if float(s["simd_score"]) >= p_gate][:15]
            else:
                students_filtered = []
            partial_name_matches = [
                {
                    "student_id": int(s["student_id"]),
                    "student_name": s["student_name"],
                    "student_display_tag": s["student_display_tag"],
                    "classroom_id": int(s["classroom_id"]),
                    "classroom_name": s["classroom_name"],
                    "school_name": s["school_name"],
                    "match_part": "tên đệm / họ (không phải tên gọi chính)",
                }
                for s in secondary_hits[:6]
            ]
        else:
            best_sscore = float(students_all[0]["simd_score"])
            min_gate = max(72.0, best_sscore - 22.0)
            students_filtered = [s for s in students_all if float(s["simd_score"]) >= min_gate][:15]
    else:
        students_filtered = []

    # Dynamic Hierarchical Tree Roll-up (`Trường -> Bậc học -> Hệ/Khoa -> Khối/Năm -> Lớp`)
    branch_map: dict[str, dict[str, Any]] = {}
    for st in students_filtered:
        bkey = f"{st['school_id']}|{st['edu_level_code']}|{st['program_id']}|{st['grade_level_num']}|{st['classroom_id']}"
        if bkey not in branch_map:
            branch_map[bkey] = {
                "school_id": int(st["school_id"]),
                "school_name": st["school_name"],
                "edu_level_code": st["edu_level_code"],
                "program_id": int(st["program_id"]),
                "program_name": st["program_name"],
                "grade_level_num": int(st["grade_level_num"]),
                "grade_label_raw": st["grade_label_raw"],
                "classroom_id": int(st["classroom_id"]),
                "classroom_name": st["classroom_name"],
                "org_branch_path": f"{st['school_name']} > {st['edu_level_code']} > {st['program_name']} > {st['grade_label_raw']} > {st['classroom_name']}",
                "matched_student_count": 0,
                "sample_students": [],
            }
        branch_map[bkey]["matched_student_count"] += 1
        if len(branch_map[bkey]["sample_students"]) < 4:
            branch_map[bkey]["sample_students"].append(
                f"{st['student_name']} ({st['student_display_tag']}, student_id={st['student_id']})"
            )
    if not branch_map and classrooms_found:
        for cl in classrooms_found[:10]:
            bkey = f"cls:{cl['classroom_id']}"
            branch_map[bkey] = {
                "school_id": cl["school_id"],
                "school_name": cl["school_name"],
                "edu_level_code": cl["edu_level_code"],
                "program_id": cl["program_id"],
                "program_name": cl["program_name"],
                "grade_level_num": cl["grade_level_num"],
                "grade_label_raw": cl["grade_label_raw"],
                "classroom_id": cl["classroom_id"],
                "classroom_name": cl["classroom_name"],
                "org_branch_path": f"{cl['school_name']} > {cl['edu_level_code']} > {cl['program_name']} > {cl['grade_label_raw']} > {cl['classroom_name']}",
                "matched_student_count": 0,
                "sample_students": [],
            }

    # Curriculum-Bound Subject Resolution from DB `active_class_ids`
    context_class_ids = set(top_class_ids)
    if not context_class_ids and len(students_filtered) == 1:
        context_class_ids.add(int(students_filtered[0]["classroom_id"]))

    subjects_found: list[dict[str, Any]] = []
    for s in raw_subjects:
        act_cids = {int(x) for x in (s.get("active_class_ids") or [])}
        bound_ok = bool(context_class_ids and (act_cids & context_class_ids))
        if context_class_ids and not bound_ok:
            continue
        subjects_found.append({
            "subject_id": int(s["entity_id_int"]),
            "subject_name": s["canonical_name"],
            "subject_code": s["code_raw"],
            "edu_level_code": s["edu_level_code"],
            "curriculum_bound": bound_ok,
            "simd_score": s["simd_score"],
        })
    if not subjects_found and raw_subjects:
        for s in raw_subjects[:6]:
            subjects_found.append({
                "subject_id": int(s["entity_id_int"]),
                "subject_name": s["canonical_name"],
                "subject_code": s["code_raw"],
                "edu_level_code": s["edu_level_code"],
                "curriculum_bound": False,
                "simd_score": s["simd_score"],
            })

    disambiguation_needed = len(students_filtered) > 1 and search_terms != [""]
    detected_program_id = int(programs_found[0]["program_id"]) if programs_found else prog_id
    duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    payload = {
        "queries_executed": search_terms,
        "hierarchy_filters_applied": {
            "entity_type": etype_filter,
            "school_id": req_sid or None,
            "edu_level_code": edu_lvl or None,
            "program_id": prog_id or None,
            "grade_level_num": None if grade_num == -999 else grade_num,
            "classroom_id": cls_id or None,
        },
        "engine": "ClickHouse 25.8 C++ SIMD + Dynamic Corpus IDF (0% Python regex, 0% hardcoded stopwords/campuses)",
        "db_user": scope.db_user,
        "schools": schools_found[:6],
        "programs": programs_found[:6],
        "classrooms": classrooms_found[:10],
        "moving_groups": moving_found[:5],
        "subjects": subjects_found[:8],
        "students": students_filtered,
        "partial_name_matches": partial_name_matches,
        "hierarchy_tree_rollup": list(branch_map.values()),
        "out_of_scope_schools_mentioned": out_of_scope_schools,
        "detected_program_id": detected_program_id,
        "disambiguation_needed": disambiguation_needed,
        "duration_ms": duration_ms,
    }
    trace = {
        "views_executed": ["ai_mcp.v_search_catalog_simd", "ai_mcp.v_search_students_simd"],
        "db_user": scope.db_user,
        "bound_uid_keys": list(scope.uid_keys),
        "curriculum_bound_class_ids": sorted(context_class_ids),
        "hierarchy_branches_matched": len(branch_map),
        "disambiguation_needed": disambiguation_needed,
        "duration_ms": duration_ms,
    }
    return payload, trace


def run_hierarchical_rag_search(
    scope: ImmutableExecutionScope,
    arguments: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    ClickHouse 25.8 Pre-Top-K ACL + HNSW Vector & Lexical Hybrid RRF + 6-Tier Override Cascade.
    """
    t0 = time.perf_counter()
    raw_query = str(arguments.get("query") or "").strip()
    if not raw_query:
        raise MiddlewareError(
            "Tham số `query` của `search_knowledge_rag` không được rỗng.",
            stage="STEP_2_VALIDATION",
            http_status=400,
        )

    folded = fold_vietnamese_ascii(raw_query)

    req_school = arguments.get("target_school_id")
    target_prog = int(arguments.get("target_program_id") or 0)
    raw_target_lvl = str(arguments.get("target_edu_level") or "").strip().upper()
    target_lvl = "" if raw_target_lvl in ("", "ALL", "*") else "".join(ch for ch in raw_target_lvl if ch.isalnum() or ch == "_")[:16]

    # 100% Dynamic DB Catalog Probe (0% hardcoded campus/program strings in Python!):
    dynamic_cat = None
    if not req_school or target_prog == 0:
        cat_probe_sql = (
            "SELECT entity_type, school_id, program_id, is_in_user_scope, simd_score "
            "FROM ai_mcp.v_search_catalog_simd("
            "p_school_ids = {sids:Array(UInt32)}, p_year_id = {yr:UInt32}, "
            "p_query = {q:String}, p_entity_type = '', p_edu_level = '', p_program_id = 0, p_grade_num = -999, p_classroom_id = 0)"
        )
        dynamic_cat = engine.execute_as_query_runner(
            cat_probe_sql,
            {"sids": list(scope.active_school_ids), "yr": int(scope.school_year_id), "q": raw_query}, scope=scope,
        )["rows"]

    if req_school is not None and int(req_school) > 0:
        req_sid = int(req_school)
        if req_sid not in scope.active_school_ids:
            raise MiddlewareError(
                f"BƯỚC 3 CHẶN VƯỢT QUYỀN CƠ SỞ RAG: Tài khoản `{scope.username}` không có quyền tra cứu "
                f"tài liệu nội bộ của cơ sở `school_id={req_sid}` (cơ sở hợp lệ: {list(scope.active_school_ids)}).",
                stage="STEP_3_RAG_ACL_PREFILTER",
                http_status=403,
            )
        target_sids = [req_sid]
    else:
        inferred_sids = sorted({
            int(r["school_id"])
            for r in (dynamic_cat or [])
            if r["entity_type"] == "school" and int(r.get("is_in_user_scope", 0)) == 1 and float(r["simd_score"]) >= 50.0
        })
        target_sids = inferred_sids if inferred_sids else list(scope.active_school_ids)

    if target_prog == 0 and dynamic_cat:
        prog_hits = [r for r in dynamic_cat if r["entity_type"] == "program" and float(r["simd_score"]) >= 42.0]
        if prog_hits:
            target_prog = int(prog_hits[0]["program_id"])
    include_overridden = 1 if bool(arguments.get("include_overridden", True)) else 0

    q_vec = compute_semantic_embedding_64d(raw_query)
    # 0% hardcoded Python stopword sets — ClickHouse `v_rag_hybrid_search` weights tokens dynamically by live Corpus IDF!
    q_tokens = list(dict.fromkeys(
        w for w in "".join(ch if ch.isalnum() else " " for ch in folded).split()
        if len(w) >= 2 or w.isdigit()
    ))[:20]
    if not q_tokens:
        q_tokens = [folded[:16] or "policy"]

    rag_sql = (
        "SELECT parent_section_id, doc_id, doc_title, section_heading, section_breadcrumb, "
        "doc_category, hierarchy_tier, tier_label, policy_topic_key, school_id, edu_level_code, "
        "program_id, classroom_id, required_domain, best_vec_rank, best_lex_rank, "
        "rrf_score, final_score, override_status, parent_raw_text "
        "FROM ai_mcp.v_rag_hybrid_search("
        "p_school_ids = {sids:Array(UInt32)}, "
        "p_year_id = {yr:UInt32}, p_target_school_ids = {tsids:Array(UInt32)}, "
        "p_target_edu_level = {tlvl:String}, p_target_program_id = {tprog:UInt32}, "
        "p_query_vec = {qv:Array(Float32)}, p_query_tokens = {qtok:Array(String)}, "
        "p_raw_query = {rq:String}, p_include_overridden = {inc:UInt8}, p_top_k = 6)"
    )
    params = {
        "sids": list(scope.active_school_ids),
        "yr": int(scope.school_year_id),
        "tsids": target_sids,
        "tlvl": target_lvl,
        "tprog": target_prog,
        "qv": q_vec,
        "qtok": q_tokens,
        "rq": raw_query,
        "inc": include_overridden,
    }

    db_res = engine.execute_as_query_runner(rag_sql, params, scope=scope)
    clean_rows, dlp_alerts = apply_egress_pii_dlp(db_res["rows"])
    llm_rows, spotlight_tag, injection_alerts, _ = apply_spotlighting_and_preview_split(clean_rows)
    duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    payload = {
        "query": raw_query,
        "engine": "ClickHouse 25.8 Pre-Top-K ACL + HNSW Vector (64D) + Lexical Hybrid RRF (k=60) + 6-Tier Override Cascade",
        "db_user": db_res["db_user"],
        "target_filters": {
            "school_ids": target_sids,
            "edu_level_code": target_lvl or "ALL",
            "program_id": target_prog or "ALL",
        },
        "columns": db_res["columns"],
        "rows": clean_rows,
        "llm_rows": llm_rows,
        "row_count": len(clean_rows),
        "spotlight_tag": spotlight_tag,
        "dlp_alerts": dlp_alerts,
        "injection_alerts": injection_alerts,
        "duration_ms": duration_ms,
    }
    trace = {
        "view_executed": "ai_mcp.v_rag_hybrid_search",
        "pre_top_k_acl_bound": list(scope.uid_keys),
        "query_tokens": q_tokens,
        "vector_dim": len(q_vec),
        "rrf_k": 60,
        "duration_ms": duration_ms,
    }
    return payload, trace


@router.get("/mcp/tools")
async def list_mcp_tools() -> dict[str, Any]:
    return {
        "protocol": "MCP Streamable HTTP (JSON-RPC 2.0) — All-in-ClickHouse v5",
        "zero_identity_in_args": True,
        "zero_python_regex": True,
        "tools": MCP_TOOLS_SPEC,
        "cache": get_cache_stats(),
    }


@router.post("/mcp")
async def mcp_jsonrpc_endpoint(request: Request) -> JSONResponse:
    """Stateless Streamable HTTP JSON-RPC 2.0 MCP Endpoint (`initialize`, `tools/list`, `tools/call`)."""
    t_req0 = time.perf_counter()
    auth_hdr = request.headers.get("authorization")
    tenant_hdr = request.headers.get("x-strict-tenant")
    debug_hdr = request.headers.get("x-debug-inspector", "0").strip()

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error: Invalid JSON"}},
        )

    rpc_id = body.get("id", 1)
    method = body.get("method", "")
    params = body.get("params") or {}

    if method == "initialize":
        return JSONResponse(
            content={
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {
                        "name": "saokhue-edu-all-in-clickhouse-mcp",
                        "version": "5.0.0",
                    },
                },
            }
        )

    # Step 1: Authenticate via `auth_header.py` (signed identity) & bind ContextVar!
    try:
        loaded_scope = await run_in_threadpool(authenticate_and_load_scope, auth_hdr, tenant_hdr, engine)
    except MiddlewareError as exc:
        total_ms = round((time.perf_counter() - t_req0) * 1000.0, 2)
        audit_id = record_audit_event(
            scope=None,
            tool_name=params.get("name", method or "unknown"),
            status="BLOCKED",
            blocked_stage=exc.stage,
            duration_ms=total_ms,
            error_message=exc.message,
            db_principal="mcp_auth_reader",
            fallback_user=exc.details,
        )
        return JSONResponse(
            status_code=exc.http_status,
            content={
                "jsonrpc": "2.0",
                "id": rpc_id,
                "error": {
                    "code": -32001 if exc.http_status == 401 else -32003,
                    "message": exc.message,
                    "data": {
                        "audit_id": audit_id,
                        "blocked_stage": exc.stage,
                        "http_status": exc.http_status,
                        "details": exc.details,
                        "duration_ms": total_ms,
                    },
                },
            },
        )

    response = await _run_authorized(loaded_scope, method, params, rpc_id, debug_hdr, t_req0)
    # Revalidate the signed identity and the policy before any tool results leave MCP.
    try:
        with bind_execution_scope(loaded_scope):
            await run_in_threadpool(authenticate_and_load_scope, auth_hdr, tenant_hdr, engine)
    except MiddlewareError as exc:
        return JSONResponse(status_code=exc.http_status, content={
            'jsonrpc': '2.0', 'id': rpc_id, 'error': {'code': -32003, 'message': exc.message,
            'data': {'blocked_stage': exc.stage, 'http_status': exc.http_status}}})
    return response


async def _run_authorized(loaded_scope, method, params, rpc_id, debug_hdr, t_req0):
    with bind_execution_scope(loaded_scope):
        scope = get_current_scope()
        # The local demo session is bound by the backend, never by a caller header.
        show_debug_sql = scope.can_debug_inspector or (bool(SCHOOL_SESSION.get()) and debug_hdr == '1')

        allowed = authorized_tables(scope)
        doc_scope = bind_documents('school', getattr(scope, 'username', None)) if has_school_context(allowed) else None
        tools = tools_for_tables(allowed, documents_enabled=doc_scope is not None)
        if method == "tools/list":
            return JSONResponse(
                content={
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {"tools": tools},
                }
            )

        if method != "tools/call":
            return JSONResponse(
                status_code=400,
                content={"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Method not found: `{method}`"}},
            )

        tool_name = params.get("name", "")
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict) or tool_name not in [t["name"] for t in tools]:
            return JSONResponse(status_code=400, content={"jsonrpc": "2.0", "id": rpc_id,
                "error": {"code": -32602, "message": "Invalid tool or arguments"}})

        # Zero-Identity Guard: reject ANY attempt to pass user_id / account_id / role_code / sso_subject in args!
        smuggled_keys = sorted(set(arguments.keys()) & FORBIDDEN_IDENTITY_ARGS)
        if smuggled_keys:
            total_ms = round((time.perf_counter() - t_req0) * 1000.0, 2)
            msg = (
                f"ZERO-IDENTITY SCHEMA GUARD CHẶN: Cấm tuyệt đối truyền tham số danh tính `{smuggled_keys}` vào MCP Tool! "
                f"Danh tính đã bị khóa bất biến trong `ContextVar` từ JWT Header (`{scope.username}`, `uid_keys={list(scope.uid_keys)}`)."
            )
            audit_id = record_audit_event(
                scope=scope,
                tool_name=tool_name,
                status="BLOCKED",
                blocked_stage="STEP_1_SCHEMA_IDENTITY_GUARD",
                raw_sql=json.dumps(arguments, ensure_ascii=False),
                duration_ms=total_ms,
                error_message=msg,
            )
            return JSONResponse(
                status_code=400,
                content={
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "error": {
                        "code": -32602,
                        "message": msg,
                        "data": {
                            "audit_id": audit_id,
                            "blocked_stage": "STEP_1_SCHEMA_IDENTITY_GUARD",
                            "rejected_keys": smuggled_keys,
                            "step1_auth_scope": scope.to_trace_dict(),
                        },
                    },
                },
            )

        # ------------------------------------------------------------------
        # TOOL 1: `get_my_scope()`
        # ------------------------------------------------------------------
        if tool_name in {"get_my_scope", "describe_data", "search_documents"}:
            if tool_name == 'search_documents':
                try:
                    payload = await doc_scope.search(arguments)
                except (ValueError, OSError) as exc:
                    invalid = isinstance(exc, ValueError)
                    message = ('Nội dung hoặc phạm vi tìm kiếm không hợp lệ.' if invalid
                               else 'Chưa đọc được tài liệu. Vui lòng thử lại.')
                    audit_id = record_audit_event(
                        scope=scope, tool_name=tool_name, status='BLOCKED', blocked_stage='DOCUMENT_SEARCH',
                        duration_ms=round((time.perf_counter() - t_req0) * 1000.0, 2),
                        error_message=message, db_principal='company_docs')
                    return JSONResponse(status_code=400 if invalid else 503, content={
                        'jsonrpc': '2.0', 'id': rpc_id, 'error': {
                            'code': -32602 if invalid else -32003, 'message': message,
                            'data': {'audit_id': audit_id, 'blocked_stage': 'DOCUMENT_SEARCH'}}})
                count = len(payload['hits'])
            elif tool_name == "describe_data":
                requested = arguments.get("tables", [])
                definitions = arguments.get("definitions", [])
                # Older clients may send query. Validate its original bounds, then ignore it.
                legacy_query = arguments.get("query", "")
                if (
                    not isinstance(legacy_query, str) or len(legacy_query) > 512
                    or set(arguments) - {"tables", "definitions", "query"}
                    or not all(isinstance(items, list) and all(isinstance(t, str) for t in items)
                               for items in (requested, definitions))
                ):
                    return JSONResponse(status_code=400, content={"jsonrpc": "2.0", "id": rpc_id,
                        "error": {"code": -32602, "message": "tables and definitions must be arrays of names"}})
                payload = describe_data(allowed, requested, definitions)
                count = len(payload["tables"])
            else:
                payload = scope.to_public_scope_payload(data_version_at=engine.last_sync_at)
                count = len(scope.grants)
            total_ms = round((time.perf_counter() - t_req0) * 1000.0, 2)
            audit_id = record_audit_event(
                scope=scope,
                tool_name=tool_name,
                status="OK",
                duration_ms=total_ms,
                row_count=count,
                db_principal="company_docs" if tool_name == "search_documents" else "mcp_auth_reader",
            )
            return JSONResponse(
                content={
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                        "structuredContent": payload,
                        "isError": False,
                        "_middleware_trace": {
                            "audit_id": audit_id,
                            "tool_name": tool_name,
                            "total_duration_ms": total_ms,
                            "step1_auth_scope": scope.to_trace_dict(),
                        },
                    },
                }
            )

        # ------------------------------------------------------------------
        # TOOL 2: `find_entities(...)` — 100% Dynamic ClickHouse C++ SIMD + Hierarchical Subtree Rollup!
        # ------------------------------------------------------------------
        if tool_name == "find_entities":
            try:
                payload, step_trace = run_simd_entity_grounding(scope, arguments)
                total_ms = round((time.perf_counter() - t_req0) * 1000.0, 2)
                audit_id = record_audit_event(
                    scope=scope,
                    tool_name="find_entities",
                    status="OK",
                    raw_sql=f"SIMD_HIERARCHY_SEARCH({json.dumps(arguments, ensure_ascii=False)})",
                    compiled_sql="ai_mcp.v_search_catalog_simd + ai_mcp.v_search_students_simd",
                    duration_ms=total_ms,
                    row_count=len(payload["students"]) + len(payload["classrooms"]) + len(payload["subjects"]),
                )
                return JSONResponse(
                    content={
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                            "structuredContent": payload,
                            "isError": False,
                            "_middleware_trace": {
                                "audit_id": audit_id,
                                "tool_name": "find_entities",
                                "total_duration_ms": total_ms,
                                "step1_auth_scope": scope.to_trace_dict(),
                                "simd_search": step_trace,
                            },
                        },
                    }
                )
            except MiddlewareError as exc:
                total_ms = round((time.perf_counter() - t_req0) * 1000.0, 2)
                audit_id = record_audit_event(
                    scope=scope,
                    tool_name="find_entities",
                    status="BLOCKED",
                    blocked_stage=exc.stage,
                    duration_ms=total_ms,
                    error_message=exc.message,
                )
                return JSONResponse(
                    status_code=exc.http_status,
                    content={
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "error": {"code": -32003, "message": exc.message, "data": {"audit_id": audit_id, "blocked_stage": exc.stage}},
                    },
                )

        # ------------------------------------------------------------------
        # TOOL 3: `query_data(sql, explanation)`
        # ------------------------------------------------------------------
        if tool_name == "query_data":
            raw_sql = str(arguments.get("sql", ""))
            explanation = str(arguments.get("explanation", ""))
            raw_col_labels = arguments.get("column_labels")
            column_labels: dict[str, str] = {}
            if isinstance(raw_col_labels, dict):
                for ck, cv in list(raw_col_labels.items())[:40]:
                    ks, vs = str(ck).strip(), str(cv).strip()
                    if ks and vs:
                        column_labels[ks] = vs[:60]
            fw_trace = None
            rw_trace = None

            try:
                fw = parse_and_validate_sql(raw_sql, allowed_tables=allowed)
                fw_trace = fw.to_trace_dict()

                rw = intersect_and_rewrite_ast(fw, scope)
                rw_trace = rw.to_trace_dict(include_internal_sql=show_debug_sql)

                exec_res = execute_rewritten_query(
                    raw_sql=raw_sql,
                    rewrite=rw,
                    scope=scope,
                    target_engine=engine,
                )
                total_ms = round((time.perf_counter() - t_req0) * 1000.0, 2)

                zero_row_reason = ""
                query_status = "OK"
                suppress_ui_table = False
                recovery_hint = ""

                if exec_res["row_count"] == 0:
                    if rw.acl_filtered_predicates:
                        query_status = "ACCESS_DENIED"
                        zero_row_reason = "OUT_OF_SCOPE_FILTER"
                        suppress_ui_table = True
                        recovery_hint = "Access restrictions affected this result. It cannot establish absence of data."
                    else:
                        zero_row_reason = "NO_MATCHING_ROWS"
                        recovery_hint = "No visible rows matched these conditions. Check the filters and available data before drawing conclusions."

                llm_content_payload = {
                    "status": query_status,
                    "columns": exec_res["columns"],
                    "row_count": exec_res["row_count"],
                    "preview_rows_count": len(exec_res["llm_rows"]),
                    "preview_truncated": exec_res["branch_split"]["llm_truncated"],
                    "rows": exec_res["llm_rows"],
                    "effective_table_scopes": rw.scope_intersection_log.get("per_table_effective_scopes", {}),
                    "scope_notice": rw.scope_notice,
                    "acl_filtered_predicates": rw.acl_filtered_predicates,
                    "spotlight_tag": exec_res["spotlight_tag"],
                }
                if zero_row_reason:
                    llm_content_payload["zero_row_reason"] = zero_row_reason
                if suppress_ui_table:
                    llm_content_payload["suppress_ui_table"] = True
                if recovery_hint:
                    llm_content_payload["recovery_hint"] = recovery_hint

                ui_structured_payload: dict[str, Any] = {
                    "status": query_status,
                    "zero_row_reason": zero_row_reason,
                    "suppress_ui_table": suppress_ui_table,
                    "explanation": explanation,
                    "column_labels": column_labels,
                    "columns": exec_res["columns"],
                    "row_count": exec_res["row_count"],
                    "rows": exec_res["rows"],  # Branch A: Up to 200 clean UI rows (0% through LLM!)
                    "scope_notice": rw.scope_notice,
                    "acl_filtered_predicates": rw.acl_filtered_predicates,
                    "cache_hit": exec_res["cache_hit"],
                    "db_user": exec_res["db_user"],
                    "engine_mode": exec_res["engine_mode"],
                    "spotlight_tag": exec_res["spotlight_tag"],
                    "injection_alerts": exec_res["injection_alerts"],
                    "dlp_alerts": exec_res["dlp_alerts"],
                    "branch_split": exec_res["branch_split"],
                    "source": {
                        "notes": exec_res["source_notes"],
                        "formulas": explain(fw.definitions_used),
                        "updated_at": engine.last_sync_at,
                    },
                }
                if show_debug_sql:
                    ui_structured_payload["compiled_sql_clickhouse"] = rw.compiled_sql_clickhouse
                    ui_structured_payload["bound_params"] = rw.bound_params
                else:
                    ui_structured_payload["compiled_sql_clickhouse"] = "[ẨN TRÊN PRODUCTION — Yêu cầu quyền SKE_AI_DEBUG_INSPECTOR]"

                return JSONResponse(
                    content={
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(llm_content_payload, ensure_ascii=False)}],
                            "structuredContent": ui_structured_payload,
                            "isError": False,
                            "_middleware_trace": {
                                "audit_id": exec_res["audit_id"],
                                "tool_name": "query_data",
                                "total_duration_ms": total_ms,
                                "debug_sql_visible": show_debug_sql,
                                "step1_auth_scope": scope.to_trace_dict(),
                                "step2_ast_firewall": fw_trace,
                                "step3_scope_rewriter": rw_trace,
                                "step4_safe_executor": {
                                    "audit_id": exec_res["audit_id"],
                                    "cache_hit": exec_res["cache_hit"],
                                    "cache_key": exec_res["cache_key"],
                                    "cache_ttl_seconds": exec_res["cache_ttl_seconds"],
                                    "engine_mode": exec_res["engine_mode"],
                                    "db_user": exec_res["db_user"],
                                    "row_count": exec_res["row_count"],
                                    "branch_split": exec_res["branch_split"],
                                    "spotlight_tag": exec_res["spotlight_tag"],
                                    "injection_alerts": exec_res["injection_alerts"],
                                    "dlp_alerts": exec_res["dlp_alerts"],
                                    "duration_ms": exec_res["duration_ms"],
                                },
                            },
                        },
                    }
                )
            except MiddlewareError as exc:
                total_ms = round((time.perf_counter() - t_req0) * 1000.0, 2)
                if not exc.stage.startswith("STEP_4"):
                    audit_id = record_audit_event(
                        scope=scope,
                        tool_name="query_data",
                        status="BLOCKED",
                        blocked_stage=exc.stage,
                        raw_sql=raw_sql,
                        compiled_sql=rw_trace["compiled_sql_clickhouse"] if (rw_trace and show_debug_sql) else "",
                        duration_ms=total_ms,
                        error_message=exc.message,
                    )
                else:
                    audit_id = "logged_in_step4"

                return JSONResponse(
                    status_code=exc.http_status,
                    content={
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "error": {
                            "code": -32003 if exc.http_status == 403 else -32602,
                            "message": exc.message,
                            "data": {
                                "audit_id": audit_id,
                                "blocked_stage": exc.stage,
                                "http_status": exc.http_status,
                                "details": exc.details,
                                "total_duration_ms": total_ms,
                                "step1_auth_scope": scope.to_trace_dict(),
                                "step2_ast_firewall": fw_trace,
                                "step3_scope_rewriter": rw_trace,
                            },
                        },
                    },
                )

        # ------------------------------------------------------------------
        # TOOL 4: `search_knowledge_rag(...)` — Pre-Top-K Hybrid RRF + 6-Tier Override!
        # ------------------------------------------------------------------
        if tool_name == "search_knowledge_rag":
            try:
                payload, rag_trace = run_hierarchical_rag_search(scope, arguments)
                total_ms = round((time.perf_counter() - t_req0) * 1000.0, 2)
                audit_id = record_audit_event(
                    scope=scope,
                    tool_name="search_knowledge_rag",
                    status="OK",
                    raw_sql=f"HYBRID_RRF_RAG({arguments.get('query', '')})",
                    compiled_sql="ai_mcp.v_rag_hybrid_search",
                    duration_ms=total_ms,
                    row_count=payload["row_count"],
                    dlp_redactions=len(payload["dlp_alerts"]),
                )
                llm_rag_payload = {
                    "query": payload["query"],
                    "row_count": payload["row_count"],
                    "sections": payload["llm_rows"],
                    "spotlight_tag": payload["spotlight_tag"],
                }
                return JSONResponse(
                    content={
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(llm_rag_payload, ensure_ascii=False)}],
                            "structuredContent": payload,
                            "isError": False,
                            "_middleware_trace": {
                                "audit_id": audit_id,
                                "tool_name": "search_knowledge_rag",
                                "total_duration_ms": total_ms,
                                "step1_auth_scope": scope.to_trace_dict(),
                                "rag_hybrid_rrf": rag_trace,
                            },
                        },
                    }
                )
            except MiddlewareError as exc:
                total_ms = round((time.perf_counter() - t_req0) * 1000.0, 2)
                audit_id = record_audit_event(
                    scope=scope,
                    tool_name="search_knowledge_rag",
                    status="BLOCKED",
                    blocked_stage=exc.stage,
                    duration_ms=total_ms,
                    error_message=exc.message,
                )
                return JSONResponse(
                    status_code=exc.http_status,
                    content={
                        "jsonrpc": "2.0",
                        "id": rpc_id,
                        "error": {"code": -32003, "message": exc.message, "data": {"audit_id": audit_id, "blocked_stage": exc.stage}},
                    },
                )

        return JSONResponse(
            status_code=404,
            content={
                "jsonrpc": "2.0",
                "id": rpc_id,
                "error": {
                    "code": -32601,
                    "message": f"Tool `{tool_name}` không tồn tại. Xem tools/list.",
                },
            },
        )
