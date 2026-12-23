"""API que a tela do painel exige (seção 2 do pacote do painel hexadecimal)."""

from __future__ import annotations

import io
import json
import random
import threading
import time
from pathlib import Path

import pytest

from app.config import get_settings
from forensics.binary_map import jobs
from forensics.binary_map.builder import CATEGORIES
from forensics.binary_map.engine import build_map
from forensics.binary_map.index_store import node_at, open_index, overlay_fields, write_index
from forensics.binary_map.search import parse_hex_pattern, search_bytes
from forensics.binary_map.source import ByteSource
from services.evidence_service import EvidenceService
from test_hex_api import _isolated_storage  # noqa: F401 - fixture autouse

HEX = Path(__file__).resolve().parents[1] / "fixtures" / "hex"
ALTERADA = HEX / "gravacao_alterada.opus"
INTEGRA = HEX / "gravacao_integra.opus"
GABARITO = json.loads((HEX / "gabarito.json").read_text(encoding="utf-8"))
API = "/api/v1/hex-inspector"


def _upload(db, case, user, path: Path):
    return EvidenceService(db).upload_evidence(
        case_id=case.id,
        filename=path.name,
        mime_type="audio/ogg",
        file_obj=io.BytesIO(path.read_bytes()),
        uploaded_by=user.id,
    )


def _ready(client, headers, db, case, user, path: Path = ALTERADA):
    evidence = _upload(db, case, user, path)
    built = client.post(f"{API}/{evidence.id}/index", headers=headers)
    assert built.status_code == 200
    return evidence


def _finish(client, headers, evidence, response):
    """Segue um job até o fim quando a resposta imediata não bastou."""
    if response.status_code != 202:
        return response.json()
    job = response.json()["job"]
    for _ in range(200):
        state = client.get(f"{API}/{evidence.id}/jobs/{job['id']}", headers=headers).json()
        if state["status"] == "done":
            return state["result"]
        assert state["status"] == "running", state
        time.sleep(0.05)
    raise AssertionError("job não terminou")


@pytest.fixture()
def index_file(tmp_path):
    payload = build_map(ALTERADA)
    path = tmp_path / "idx.sqlite"
    write_index(path, payload)
    return path, payload


def test_node_at_uses_interval_index_and_matches_full_scan(index_file):
    path, payload = index_file
    conn = open_index(path)
    try:
        plan = " ".join(
            row[-1]
            for row in conn.execute(
                "EXPLAIN QUERY PLAN SELECT node_id FROM spans WHERE bin BETWEEN 0 AND 0 AND lo < 5 AND hi > 4"
            ).fetchall()
        )
        assert "spans_bin" in plan
        for offset in random.Random(7).sample(range(payload["file_size"]), 300) + [0, 38, 10713, 31789]:
            expected = {
                node["id"]
                for node in payload["nodes"]
                if node["view"] == "file" and any(a <= offset < a + n for a, n in node["ranges"])
            }
            assert {node["id"] for node in node_at(conn, offset)} == expected
    finally:
        conn.close()


def test_overlay_returns_every_leaf_field_in_range(index_file):
    path, payload = index_file
    conn = open_index(path)
    try:
        fields, truncated = overlay_fields(conn, 0, 4096)
    finally:
        conn.close()
    assert not truncated
    expected = {
        node["id"]
        for node in payload["nodes"]
        if node["children_count"] == 0
        and node["view"] == "file"
        and any(a < 4096 and a + n > 0 for a, n in node["ranges"])
    }
    assert {item["id"] for item in fields} == expected
    for item in fields:
        assert set(item) >= {"id", "name", "ranges", "category", "status", "display", "path"}
        assert item["category"] in CATEGORIES
        assert item["path"][0]["name"] == "Arquivo"
        assert item["path"][-1]["id"] == item["id"]


def test_nodes_at_and_overlay_routes(client, db_session, sample_case, test_user, auth_headers):
    evidence = _ready(client, auth_headers, db_session, sample_case, test_user)
    at = client.get(f"{API}/{evidence.id}/nodes/at", params={"offset": 38}, headers=auth_headers).json()
    assert at["nodes"][0]["label"] == "Pre-skip"
    assert at["nodes"][0]["value"] == GABARITO["pre_skip"]["valor"]
    assert [item["name"] for item in at["path"]][0] == "Arquivo"
    assert at["path"][-1]["name"] == "Pre-skip"
    overlay = client.get(f"{API}/{evidence.id}/overlay", params={"offset": 0, "length": 65536}, headers=auth_headers)
    assert overlay.status_code == 200
    names = {item["name"] for item in overlay.json()["fields"]}
    assert {"Captura", "CRC", "Pre-skip"} <= names
    too_big = client.get(f"{API}/{evidence.id}/overlay", params={"offset": 0, "length": 65537}, headers=auth_headers)
    assert too_big.status_code == 422


def test_panel_support_around_unit_and_field_path(client, db_session, sample_case, test_user, auth_headers):
    evidence = _ready(client, auth_headers, db_session, sample_case, test_user)
    root = client.get(f"{API}/{evidence.id}/nodes", headers=auth_headers).json()["nodes"][0]
    pages = client.get(
        f"{API}/{evidence.id}/nodes", params={"parent": root["id"], "limit": 500}, headers=auth_headers
    ).json()["nodes"]
    target = pages[7]
    around = client.get(
        f"{API}/{evidence.id}/nodes",
        params={"parent": root["id"], "limit": 5, "around": target["id"]},
        headers=auth_headers,
    ).json()
    assert around["cursor"] == 5 and target["id"] in {node["id"] for node in around["nodes"]}
    missing = client.get(
        f"{API}/{evidence.id}/nodes", params={"parent": root["id"], "around": 10**9}, headers=auth_headers
    )
    assert missing.status_code == 404

    repeat = next(item for item in GABARITO["gravacao_alterada.opus"]["achados"] if item["codigo"] == "OPUS_REPEAT")
    overlay = client.get(
        f"{API}/{evidence.id}/overlay", params={"offset": repeat["primeiro_offset"], "length": 1}, headers=auth_headers
    ).json()
    with_unit = [item for item in overlay["fields"] if item.get("unit")]
    assert with_unit and abs(with_unit[0]["unit"]["time"] - repeat["tempos_s"][0]) < 1e-6

    search = _finish(
        client,
        auth_headers,
        evidence,
        client.post(f"{API}/{evidence.id}/search", json={"mode": "field", "pattern": "Pre-skip"}, headers=auth_headers),
    )
    hit = search["hits"][0]
    assert [step["name"] for step in hit["path"]][0] == "Arquivo" and hit["path"][-1]["name"] == "Pre-skip"
    assert {"children_count", "has_finding", "category", "status"} <= set(hit)


def test_node_pages_bring_every_level_in_one_request(client, db_session, sample_case, test_user, auth_headers):
    evidence = _ready(client, auth_headers, db_session, sample_case, test_user)
    path = client.get(f"{API}/{evidence.id}/nodes/at", params={"offset": 10713}, headers=auth_headers).json()["path"]
    ids = [step["id"] for step in path[1:]]
    query = "&".join(f"around={i}" for i in ids)
    pages = client.get(f"{API}/{evidence.id}/nodes/pages?{query}", headers=auth_headers).json()["pages"]
    assert len(pages) == len(ids)
    for page, step, parent in zip(pages, path[1:], path[:-1]):
        assert page["parent"] == parent["id"]
        assert step["id"] in {node["id"] for node in page["nodes"]}
        assert page["cursor"] % 500 == 0 and page["total"] >= len(page["nodes"])


def test_index_refuses_same_size_change_without_writing(client, db_session, sample_case, test_user, auth_headers, tmp_path):
    evidence = _upload(db_session, sample_case, test_user, ALTERADA)
    target = Path(evidence.file_path)
    data = bytearray(target.read_bytes())
    data[5000] ^= 0xFF
    target.write_bytes(bytes(data))
    response = client.post(f"{API}/{evidence.id}/index", headers=auth_headers)
    assert response.status_code == 409
    assert response.headers["x-hex-reason"] == "file_changed"
    root = Path(get_settings().RESULTS_DIR) / "hex-index" / str(evidence.id)
    assert not any(root.rglob("*.sqlite"))


def test_index_build_is_a_job_shared_by_concurrent_calls():
    manager = jobs.JobManager()
    release = threading.Event()
    job = manager.submit("index", "perito-a", "ev-1", lambda j: release.wait(5) and {"ok": True})
    assert manager.find_running("index", "ev-1") is job
    assert manager.get(job.id, "perito-b", "ev-1") is job
    release.set()
    assert manager.wait(job, 5) and job.status == "done"
    assert manager.find_running("index", "ev-1") is None


def test_nodes_bring_total_value_category_and_finding_flag(client, db_session, sample_case, test_user, auth_headers):
    evidence = _ready(client, auth_headers, db_session, sample_case, test_user)
    roots = client.get(f"{API}/{evidence.id}/nodes", headers=auth_headers).json()
    assert roots["total"] == 1
    root = roots["nodes"][0]
    assert root["label"] == "Arquivo" and root["has_finding"] is True
    page = client.get(f"{API}/{evidence.id}/nodes", params={"parent": root["id"], "limit": 5}, headers=auth_headers).json()
    assert page["total"] == root["children_count"]
    assert len(page["nodes"]) == 5 and page["next_cursor"] == 5
    for node in page["nodes"]:
        assert {"value", "category", "has_finding", "help"} <= set(node)
    flagged = [node for node in page["nodes"] if node["has_finding"]]
    rest = client.get(
        f"{API}/{evidence.id}/nodes", params={"parent": root["id"], "cursor": 5, "limit": 500}, headers=auth_headers
    ).json()
    flagged += [node for node in rest["nodes"] if node["has_finding"]]
    assert any(node["label"] == "Página 7" for node in flagged)


def test_time_lists_units_and_reduces_by_range(client, db_session, sample_case, test_user, auth_headers):
    evidence = _ready(client, auth_headers, db_session, sample_case, test_user)
    full = client.get(f"{API}/{evidence.id}/time", headers=auth_headers).json()
    assert full["total"] == GABARITO["gravacao_alterada.opus"]["pacotes_audio"]
    assert full["reduced"] is False and len(full["units"]) == full["total"]
    unit = full["units"][0]
    assert {"time", "duration", "offset", "size"} <= set(unit)
    assert any(span["code"] == "OPUS_REPEAT" for span in full["finding_spans"])
    crc = [span for span in full["finding_spans"] if span["code"] == "OGG_CRC"]
    assert crc, "CRC fica no cabeçalho, fora dos pacotes: a faixa vem da página"
    page = next(u for u in full["units"] if u["offset"] > crc[0]["offset"])
    assert crc[0]["start"] == page["time"] and 0 < crc[0]["end"] - crc[0]["start"] <= 1.0 + 1e-6
    small = client.get(f"{API}/{evidence.id}/time", params={"max_points": 10}, headers=auth_headers).json()
    assert small["reduced"] is True and len(small["units"]) <= 10
    assert sum(item["count"] for item in small["units"]) == full["total"]
    window = client.get(f"{API}/{evidence.id}/time", params={"start": 3.0, "end": 4.0}, headers=auth_headers).json()
    assert window["units"] and all(3.0 - 0.1 < item["time"] < 4.0 for item in window["units"])
    match = client.get(f"{API}/{evidence.id}/time", params={"seconds": 8.0}, headers=auth_headers).json()["match"]
    assert match["time"] <= 8.0 < match["time"] + match["duration"] + 1e-9
    for seconds in (3.0, 1.0, 0.02):
        boundary = client.get(f"{API}/{evidence.id}/time", params={"seconds": seconds}, headers=auth_headers).json()
        assert abs(boundary["match"]["time"] - seconds) < 1e-6


def test_stats_whole_file_in_at_most_2000_points(client, db_session, sample_case, test_user, auth_headers):
    evidence = _ready(client, auth_headers, db_session, sample_case, test_user)
    result = _finish(client, auth_headers, evidence, client.get(f"{API}/{evidence.id}/stats", headers=auth_headers))
    assert result["scope"] == "file"
    assert 0 < len(result["entropy"]) <= 2000
    assert result["block"] == 256 and result["random_reference"]["mean"] == 7.17
    assert result["histogram"]["length"] == evidence.file_size
    cached = client.get(f"{API}/{evidence.id}/stats", headers=auth_headers)
    assert cached.status_code == 200 and cached.json()["entropy"] == result["entropy"]


def test_long_operation_becomes_job_with_progress_and_cancel():
    manager = jobs.JobManager()

    def slow(job):
        for i in range(200):
            job.report(i / 200, partial={"i": i})
            time.sleep(0.01)
        return {"ok": True}

    job = manager.submit("demo", "u", "e", slow)
    assert manager.wait(job, 0.05) is False
    time.sleep(0.1)
    state = job.public()
    assert state["status"] == "running" and 0 < state["progress"] < 1 and state["partial"]
    manager.cancel(job)
    assert manager.wait(job, 2.0)
    assert job.public()["status"] == "cancelled"
    finished = manager.submit("demo", "u", "e", lambda j: {"ok": True})
    assert manager.wait(finished, 2.0) and finished.public()["result"] == {"ok": True}
    assert manager.get(finished.id, "outro", "e") is None


def test_search_continues_as_job_after_immediate_window(client, db_session, sample_case, test_user, auth_headers, monkeypatch):
    evidence = _ready(client, auth_headers, db_session, sample_case, test_user)
    monkeypatch.setattr(jobs, "IMMEDIATE_WAIT_S", 0.0)
    pages = GABARITO["gravacao_alterada.opus"]["paginas"]
    response = client.post(f"{API}/{evidence.id}/search", json={"mode": "hex", "pattern": "4F 67 67 53"}, headers=auth_headers)
    assert response.status_code in (200, 202)
    result = _finish(client, auth_headers, evidence, response)
    assert result["count"] == pages
    monkeypatch.setattr(jobs, "IMMEDIATE_WAIT_S", 5.0)
    number = client.post(
        f"{API}/{evidence.id}/search",
        json={"mode": "number", "pattern": "312", "width": 0, "endian": "both"},
        headers=auth_headers,
    ).json()
    assert 38 in number["hits"]
    field = client.post(f"{API}/{evidence.id}/search", json={"mode": "field", "pattern": "pre-skip"}, headers=auth_headers).json()
    assert field["hits"][0]["offset"] == 38


def test_wildcard_search_matches_brute_force(tmp_path):
    rng = random.Random(3)
    data = bytes(rng.choice(b"\x4f\x67\x53\x00\xff") for _ in range(300_000))
    path = tmp_path / "r.bin"
    path.write_bytes(data)
    for text in ("4F 67 ?? 53", "?? 67 67", "4? 67", "00 FF 00"):
        pattern = parse_hex_pattern(text)
        expected = []
        for i in range(len(data) - len(pattern) + 1):
            ok = True
            for j, item in enumerate(pattern):
                byte = data[i + j]
                if item is None:
                    continue
                if isinstance(item, tuple):
                    if (item[1] is not None and byte >> 4 != item[1]) or (item[2] is not None and byte & 15 != item[2]):
                        ok = False
                        break
                elif byte != item:
                    ok = False
                    break
            if ok:
                expected.append(i)
        with ByteSource(path) as src:
            got = search_bytes(src, pattern, 0, len(data), limit=10**9, timeout=float("inf"))["hits"]
        assert got == expected, text


def test_patterns_structural_repeat_gives_both_ranges(client, db_session, sample_case, test_user, auth_headers):
    altered = _ready(client, auth_headers, db_session, sample_case, test_user)
    result = _finish(
        client, auth_headers, altered, client.post(f"{API}/{altered.id}/patterns", json={"kind": "structural"}, headers=auth_headers)
    )
    expected = next(item for item in GABARITO["gravacao_alterada.opus"]["achados"] if item["codigo"] == "OPUS_REPEAT")
    rep = result["repeats"][0]
    assert rep["count"] == expected["pacotes"]
    assert rep["first"]["offset"] == expected["primeiro_offset"]
    assert rep["second"]["offset"] == expected["segundo_offset"]
    assert [round(rep["first"]["time"], 3), round(rep["second"]["time"], 3)] == expected["tempos_s"]
    assert rep["first"]["ranges"] and rep["second"]["ranges"]
    intact = _ready(client, auth_headers, db_session, sample_case, test_user, INTEGRA)
    clean = _finish(
        client, auth_headers, intact, client.post(f"{API}/{intact.id}/patterns", json={"kind": "structural"}, headers=auth_headers)
    )
    assert clean["repeats"] == []


def test_compare_structure_by_field(client, db_session, sample_case, test_user, auth_headers):
    altered = _ready(client, auth_headers, db_session, sample_case, test_user)
    intact = _upload(db_session, sample_case, test_user, INTEGRA)
    response = client.post(
        f"{API}/{altered.id}/compare",
        json={"reference_ids": [str(intact.id)], "mode": "structure"},
        headers=auth_headers,
    )
    result = _finish(client, auth_headers, altered, response)["comparisons"][0]["result"]
    rows = {row["label"]: row for row in result["summary_rows"]}
    assert rows["Páginas"]["a"] == 18 and rows["Páginas"]["b"] == 17 and rows["Páginas"]["different"]
    assert rows["Bytes não identificados"]["a"] == 616 and rows["Bytes não identificados"]["b"] == 0
    assert rows["Vendor"]["different"] is False
    assert isinstance(result["first_difference"], int)

    # Paginas alinhadas antes dos campos: a pagina inserida nao desloca a comparacao do resto.
    assert result["aligned"] is True
    assert result["unit_counts"] == {"equal": 9, "shifted": 7, "changed": 1, "inserted": 3, "removed": 0}
    inserted = [c for c in result["unit_changes"] if c["op"] == "inserted"]
    assert [c["a_label"] for c in inserted] == ["Página 10", "Lacuna entre páginas", "Bytes após a última página"]
    assert inserted[0]["copy_of"] == {"label": "Página 5", "offset": 6498}
    assert [(c["a_label"], c["b_label"]) for c in result["unit_changes"] if c["op"] == "changed"] == [("Página 7", "Página 7")]
    gap = next(item for item in GABARITO["gravacao_alterada.opus"]["achados"] if item["codigo"] == "OGG_GAP")
    trailing = next(item for item in GABARITO["gravacao_alterada.opus"]["achados"] if item["codigo"] == "OGG_TRAILING")
    assert (inserted[1]["a_offset"], inserted[1]["a_length"]) == (gap["offset"], gap["tamanho"])
    assert (inserted[2]["a_offset"], inserted[2]["a_length"]) == (trailing["offset"], trailing["tamanho"])

    real = [d for d in result["field_differences"] if not d["consequence"]]
    crc = next(item for item in GABARITO["gravacao_alterada.opus"]["achados"] if item["codigo"] == "OGG_CRC")
    assert {d["path"].split(" › ")[-1] for d in real} == {"CRC", "Áudio comprimido"}
    assert all(d["path"].startswith("Página 7") for d in real)
    assert any(d["a_offset"] == crc["offset"] for d in real)
    assert result["field_counts"]["different"] == len(real) == 2
    consequence = {d["path"].split(" › ")[-1] for d in result["field_differences"] if d["consequence"]}
    assert consequence == {"Sequência", "Granule", "CRC"}
    assert result["field_counts"]["consequence"] == 21


def test_json_tree_opens_several_levels_in_one_call(client, db_session, sample_case, test_user, auth_headers):
    path = HEX.parent / "containers" / "estrutura.json"
    evidence = _ready(client, auth_headers, db_session, sample_case, test_user, path)
    url = f"{API}/{evidence.id}/nodes/expand"
    pages = client.get(url, params={"parent": 1, "limit": 300}, headers=auth_headers).json()["pages"]
    assert [n["label"] for n in pages[0]["nodes"]] == ["laudo", "perito", "itens"]
    assert [n["label"] for n in pages[1]["nodes"]] == ["nome", "matricula", "ativo"]
    assert client.get(url, params={"parent": 1, "limit": 99_999}, headers=auth_headers).status_code == 422


def test_ready_template_models_can_be_created_and_applied(client, db_session, sample_case, test_user, auth_headers):
    evidence = _ready(client, auth_headers, db_session, sample_case, test_user)
    models = client.get("/api/v1/hex-inspector/templates/models", headers=auth_headers).json()["models"]
    assert {m["id"] for m in models} >= {"elf", "jpeg", "wav"}
    model = next(m for m in models if m["id"] == "wav")
    created = client.post(
        "/api/v1/hex-inspector/templates", json={"name": model["title"], "source": model["source"]}, headers=auth_headers
    )
    assert created.status_code == 200, created.text
    applied = client.post(f"{API}/{evidence.id}/templates/{created.json()['id']}/apply", headers=auth_headers).json()
    # O arquivo de teste não é WAV: a leitura para na assinatura e diz por quê.
    assert applied["partial"] is True and "linha" in applied["stop_reason"]
