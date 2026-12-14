"""اختبارات corrections.db: التصحيحات اقتراحات فقط ولا تُطبّق تلقائياً."""

from orthopaedic_knowledge.storage import CorrectionsStore, connect


def test_record_and_lookup(tmp_path):
    store = CorrectionsStore(tmp_path / "c.db")
    try:
        cid = store.record(
            "term", "avascular necrosis", "ar_preferred",
            "النخر العظمي اللاوعائي", reviewer="DR_A",
        )
        assert cid == 1
        rule = store.lookup("term", "avascular necrosis", "ar_preferred")
        assert rule is not None
        assert rule["new_value"] == "النخر العظمي اللاوعائي"
        assert store.lookup("term", "unknown", "ar_preferred") is None
    finally:
        store.close()


def test_single_correction_is_suggestion_only(tmp_path):
    store = CorrectionsStore(tmp_path / "c.db")
    conn = connect(tmp_path / "k.db")
    try:
        conn.execute("INSERT INTO concepts (concept_id, specialty) VALUES ('C-000001','Ortho')")
        conn.execute(
            """INSERT INTO terms (concept_id, lang, term_text, term_norm, role, status)
               VALUES ('C-000001','en','Avascular Necrosis','avascular necrosis','preferred','UNPROVEN')"""
        )
        conn.execute(
            """INSERT INTO terms (concept_id, lang, term_text, term_norm, role, status)
               VALUES ('C-000001','ar','النخر اللاوعائي','النخر اللاوعائي','preferred','UNPROVEN')"""
        )
        conn.commit()
        before = [tuple(row) for row in conn.execute(
            "SELECT term_text, role, status FROM terms ORDER BY term_id"
        )]

        store.record(
            "term", "avascular necrosis", "ar_preferred",
            "النخر العظمي اللاوعائي", reviewer="DR_A",
        )
        assert store.apply_ar_preferred(conn, "avascular necrosis") == 0

        after = [tuple(row) for row in conn.execute(
            "SELECT term_text, role, status FROM terms ORDER BY term_id"
        )]
        assert after == before
        log = store.applications()
        assert log[-1]["result"] == "BLOCKED"
        assert "preview" in log[-1]["detail"]
    finally:
        conn.close()
        store.close()


def test_missing_concept_does_not_apply_or_mutate(tmp_path):
    store = CorrectionsStore(tmp_path / "c.db")
    conn = connect(tmp_path / "k.db")
    try:
        store.record("term", "ghost term", "ar_preferred", "لا وجود")
        assert store.apply_ar_preferred(conn, "ghost term") == 0
        assert store.applications()[-1]["result"] == "BLOCKED"
        assert conn.execute("SELECT COUNT(*) FROM terms").fetchone()[0] == 0
    finally:
        conn.close()
        store.close()
