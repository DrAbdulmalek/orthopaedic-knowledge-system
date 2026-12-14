"""حلقة التصحيح المستمرة — corrections.db منفصلة + تطبيق آلي (Auto-apply).

القاعدة: كل تعديل بشري = قاعدة قابلة لإعادة التطبيق. قبل كتابة أي اقتراح
آلي جديد تُستشار هذه القاعدة؛ إن وُجدت قاعدة مطابقة فهي **تتفوق** على
اقتراح المحرك (المحرك يقترح، المستخدم يقرر، والقرار يُعاد تطبيقه دائماً).
"""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path


class CorrectionsStore:
    """غلاف corrections.db — قاعدة منفصلة عمداً عن القاعدة المعرفية."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            resources.files("orthopaedic_knowledge.storage")
            .joinpath("corrections_schema.sql").read_text(encoding="utf-8")
        )
        self.conn.commit()
        self._ensure_entity_v2()

    def _ensure_entity_v2(self) -> None:
        """هجرة قيد entity: إضافة 'conflict' و'delta' لقواعد قديمة.

        SQLite لا يدعم ALTER لـ CHECK، فإعادة البناء هي الطريق الوحيد —
        الصفوف كلها محفوظة، وجدول correction_applications لا يُلمس أصلاً
        (مرجعية FK تبقى على اسم corrections الذي يعود بالـ RENAME).
        التنظيف الذاتي في المقدمة يجعلها idempotent عند أي انقطاع.
        """
        row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='corrections'"
        ).fetchone()
        if row is None or "'conflict'" in row["sql"]:
            return  # قاعدة جديدة أو مهاجرة سابقاً
        ddl = resources.files("orthopaedic_knowledge.storage").joinpath(
            "corrections_schema.sql").read_text(encoding="utf-8")
        segment = ddl.split("CREATE TABLE IF NOT EXISTS", 1)[1].split(";", 1)[0]
        body = segment[segment.index("("):]  # جسم الأعمدة فقط بعد إسقاط الاسم
        cols = ("entity, match_rule, entity_key, field, old_value,"
                " new_value, reviewer, created_at")
        self.conn.executescript(f"""
            DROP TABLE IF EXISTS __corrections_v2;
            PRAGMA foreign_keys=OFF;
            CREATE TABLE __corrections_v2{body};
            INSERT INTO __corrections_v2 ({cols}) SELECT {cols} FROM corrections;
            DROP TABLE corrections;
            ALTER TABLE __corrections_v2 RENAME TO corrections;
            CREATE INDEX IF NOT EXISTS idx_corr_lookup
                ON corrections(entity, match_rule, entity_key);
            PRAGMA foreign_keys=ON;
        """)

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ كتابة
    def record(
        self,
        entity: str,
        entity_key: str,
        field: str,
        new_value: str,
        *,
        match_rule: str = "norm_term",
        old_value: str | None = None,
        reviewer: str | None = None,
    ) -> int:
        """سجّل قرار مراجع بشري كقاعدة دائمة."""
        if match_rule not in {"exact_id", "norm_term"}:
            raise ValueError(f"match_rule غير قانوني: {match_rule!r}")
        cur = self.conn.execute(
            """INSERT INTO corrections (entity, match_rule, entity_key, field,
                                        old_value, new_value, reviewer)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (entity, match_rule, entity_key, field, old_value, new_value, reviewer),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    # ------------------------------------------------------------------ قراءة
    def lookup(self, entity: str, entity_key: str, field: str) -> sqlite3.Row | None:
        """أحدث قاعدة مطابقة (exact_id أولاً ثم norm_term)."""
        row = self.conn.execute(
            """SELECT * FROM corrections
               WHERE entity=? AND entity_key=? AND field=?
               ORDER BY (match_rule='exact_id') DESC, correction_id DESC LIMIT 1""",
            (entity, entity_key, field),
        ).fetchone()
        return row

    # ------------------------------------------------------- التطبيق الآلي (معطّل بأمان)
    def apply_ar_preferred(self, knowledge_conn: sqlite3.Connection, en_norm: str) -> int:
        """لا تطبّق التصحيحات تلقائياً.

        التصحيح البشري يُحفظ كاقتراح فقط. إعادة تطبيق قاعدة ناتجة عن تصحيح
        واحد قد تعمم اختياراً محلياً على مفاهيم/سياقات أخرى، كما أن المسار
        القديم لا يوفّر preview وموافقة مستقلة وتراجعاً ذرياً. لذلك يُسجّل
        الطلب BLOCKED دون تعديل knowledge.db. يلزم تنفيذ واجهة اعتماد قابلة
        للتراجع قبل إعادة تمكين أي تطبيق.
        """
        rule = self.lookup("term", en_norm, "ar_preferred")
        if rule is None:
            return 0
        self._log(
            rule["correction_id"],
            "term",
            en_norm,
            "BLOCKED",
            "اقتراح فقط: يتطلب preview وموافقة صريحة وآلية تراجع؛ لا تطبيق تلقائي",
        )
        return 0

    def _log(self, correction_id: int, target_entity: str, target_key: str, result: str, detail: str) -> None:
        self.conn.execute(
            """INSERT INTO correction_applications (correction_id, target_entity, target_key, result, detail)
               VALUES (?, ?, ?, ?, ?)""",
            (correction_id, target_entity, target_key, result, detail),
        )
        self.conn.commit()

    def applications(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM correction_applications ORDER BY application_id"
        )]

    def all_rules(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM corrections ORDER BY correction_id"
        )]


def _norm(value: str) -> str:
    from ..terminology.normalizer_ar import norm_ar

    return norm_ar(value)
