"""AI papers: scoring, intro extraction, the batch flow, quizzes, marking and reviews (Claude is replaced by a fake)."""

import json
from datetime import datetime
from types import SimpleNamespace as NS

import pytest
from conftest import set_now

from gapa import clock, db, llm, papers

SUMMARY = {"tldr": "It loops.", "key_points": ["a", "b", "c"], "why_it_matters": "faster", "glossary": []}
QUIZ = {
    "mcq": [
        {"question": f"Q{i}", "options": ["A", "B", "C", "D"], "answer_index": i % 4, "explanation": "why"} for i in range(5)
    ],
    "free_text": {"question": "Explain it", "model_answer": "It loops"},
}


def message(obj: dict, inp: int = 3000, out: int = 800) -> NS:
    """
    A fake Messages API response carrying JSON text.

    :param obj: Object to return as the text block
    :param inp: Input tokens
    :param out: Output tokens
    :return: Message-like object
    """
    usage = NS(
        input_tokens=inp,
        output_tokens=out,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
        cache_creation=None,
        server_tool_use=None,
    )
    return NS(model="claude-haiku-5-5", usage=usage, content=[NS(type="text", text=json.dumps(obj))])


def candidate(pid: str, upvotes: int = 10, orgs: list[str] | None = None, title: str = "Some Paper") -> dict:
    """
    A paper candidate as fetch_hf returns it.

    :param pid: arXiv id
    :param upvotes: Hugging Face upvotes
    :param orgs: Organizations
    :param title: Title
    :return: Candidate
    """
    return {
        "arxiv_id": pid,
        "title": title,
        "abstract": "We study loops.",
        "authors": ["A. Author"],
        "orgs": orgs or [],
        "published": "2026-12-10",
        "upvotes": upvotes,
        "citations": None,
    }


@pytest.fixture
def fake_claude(monkeypatch):
    """
    Replace the Claude client and llm.ask; record what was asked.

    :param monkeypatch: pytest's monkeypatch fixture
    :return: State dictionary (requests, batch status, failing custom ids, asks)
    """
    state = {"requests": [], "status": "in_progress", "fail": set(), "asks": [], "grade": {"score": 2, "feedback": "Good"}}

    class Batches:
        def create(self, requests):
            state["requests"] = requests
            return NS(id="msgbatch_1")

        def retrieve(self, _id):
            return NS(processing_status=state["status"])

        def results(self, _id):
            for r in state["requests"]:
                ok = r["custom_id"] not in state["fail"]
                yield NS(
                    custom_id=r["custom_id"],
                    result=NS(type="succeeded" if ok else "errored", message=message(SUMMARY) if ok else None),
                )

    def ask(job, **kw):
        state["asks"].append((job, kw))
        schema = kw["output_config"]["format"]["schema"]
        obj = QUIZ if schema is papers.QUIZ_SCHEMA else state["grade"] if schema is papers.GRADE_SCHEMA else SUMMARY
        m = message(obj)
        return m, llm.record(job, m)

    monkeypatch.setattr(llm, "client", lambda: NS(messages=NS(batches=Batches())))
    monkeypatch.setattr(llm, "ask", ask)
    return state


@pytest.fixture
def picked(monkeypatch):
    """
    Skip the internet: a fixed set of five candidates and no introductions.

    :param monkeypatch: pytest's monkeypatch fixture
    :return: The candidates
    """
    cands = [candidate(f"2612.0000{i}", upvotes=100 - i * 10) for i in range(5)]
    monkeypatch.setattr(papers, "pick", lambda n=papers.PICKS: [dict(c, score=1.0, reasons=["x"], labs=[]) for c in cands])
    monkeypatch.setattr(papers, "intro_text", lambda _id: "")
    return cands


# ---------------- scoring ----------------


def test_lab_matching_is_word_based():
    assert papers._labs(["GoogleDeepMind", "Google Research"]) == ["Google DeepMind"]
    assert papers._labs(["AI at Meta"]) == ["Meta"]
    assert papers._labs(["Metadata Lab", "Fairness Group", "Applied AI"]) == []


def test_paper_names():
    assert papers._paper_name("LingSante-3.1-flash: Pushing the Frontier") == "lingsante-3.1-flash"
    assert papers._paper_name("Depth Pro 2: Sharp Depth") == "depth pro 2"
    assert papers._paper_name("A study of things that happen") is None


def test_score_rewards_upvotes_labs_blogs_and_citations():
    plain = candidate("1", upvotes=7)
    lab = candidate("2", upvotes=7, orgs=["Anthropic"], title="FastFrames: Video Generation")
    lab["citations"] = 1
    posts = [("Apple ML", "introducing fastframes, video at interactive speed")]
    papers.score(plain, posts)
    papers.score(lab, posts)
    assert plain["score"] == 6.0  # 2 * log2(8)
    assert lab["score"] == 6.0 + 4 + 3 + 1.5  # + lab + blog + 1.5 * log2(2)
    assert lab["reasons"] == ["7 upvotes on Hugging Face", "Anthropic", "mentioned on the Apple ML blog", "1 citation"]


def test_intro_is_taken_from_section_one(monkeypatch):
    page = (
        '<html><nav>1 Introduction 2 Method</nav><article><section id="S1" class="ltx_section"><h2>1 Introduction</h2>'
        '<p>Loops &amp; layers <math>x^2</math> matter.</p></section><section id="S2"><p>Method</p></section></article>'
    )
    monkeypatch.setattr(papers, "_get", lambda url, timeout=20: page.encode())
    assert papers.intro_text("2612.00001") == "1 Introduction Loops & layers matter."
    monkeypatch.setattr(papers, "_get", lambda url, timeout=20: (_ for _ in ()).throw(OSError("404")))
    assert papers.intro_text("2612.00001") == ""


def test_pick_skips_papers_already_shown(monkeypatch):
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO papers (arxiv_id, week_id, title, authors, orgs, abstract, source_text, score, reasons,"
            " created_at) VALUES ('2612.00001', '2026-W50', 't', '[]', '[]', 'a', 'a', 1, '[]', 'x')"
        )
    monkeypatch.setattr(
        papers, "fetch_hf", lambda: {c["arxiv_id"]: c for c in [candidate("2612.00001", 500), candidate("2612.00002", 5)]}
    )
    monkeypatch.setattr(papers, "fetch_lab_blogs", lambda: [])
    monkeypatch.setattr(papers, "enrich_semantic_scholar", lambda cands: None)
    assert [c["arxiv_id"] for c in papers.pick()] == ["2612.00002"]


# ---------------- weekly batch ----------------


def test_batch_flow_records_half_price_and_retries_failures(client, fake_claude, picked):
    started = papers.start_weekly()
    assert started["batch_id"] == "msgbatch_1" and len(fake_claude["requests"]) == 5
    assert all(r["custom_id"].startswith("p_2612_") for r in fake_claude["requests"])  # no dots allowed in ids
    assert {p["status"] for p in client.get("/api/papers").json()["papers"]} == {"pending"}
    with pytest.raises(RuntimeError):
        papers.start_weekly()  # one batch at a time

    assert papers.poll_batch() is None  # still running
    fake_claude["status"] = "ended"
    fake_claude["fail"] = {"p_2612_00004"}
    done = papers.poll_batch()
    assert done["done"] == 5
    assert papers.poll_batch() is None  # already collected
    assert {p["status"] for p in client.get("/api/papers").json()["papers"]} == {"unread"}
    with db.connect() as conn:
        costs = [r["cost_usd"] for r in conn.execute("SELECT cost_usd FROM api_usage ORDER BY id")]
    full = (3000 * 0.10 + 800 * 0.50) / 1e6  # Haiku 5.5 list price for one summary
    assert costs[:4] == pytest.approx([full / 2] * 4)  # batch results at half price
    assert costs[4] == pytest.approx(full)  # the failed one, redone directly
    assert [a[0] for a in fake_claude["asks"]] == ["ai_papers"]


def test_a_batch_is_never_collected_twice(fake_claude, picked):
    papers.start_weekly()
    fake_claude["status"] = "ended"
    with db.connect() as conn:  # someone else (the server) claimed it first
        conn.execute("INSERT INTO task_runs (task, period, ts) VALUES ('papers_collect', 'msgbatch_1', 'x')")
    assert papers.poll_batch() is None
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM api_usage").fetchone()[0] == 0


def test_weekly_trigger_only_on_weekend_opens(monkeypatch, fake_claude, picked):
    from gapa import runtime, tasks

    monkeypatch.setattr(runtime, "ON_MAC", True)  # Mac behaviour; the server's fixed times are in test_server.py
    tasks.make_weekly_papers(opened=True)  # Wednesday: nothing
    assert fake_claude["requests"] == []
    set_now(monkeypatch, datetime(2026, 12, 19, 10, 0, tzinfo=clock.TZ))
    tasks.make_weekly_papers(opened=False)  # Saturday but not just opened
    assert fake_claude["requests"] == []
    tasks.make_weekly_papers(opened=True)
    assert len(fake_claude["requests"]) == 5


# ---------------- reading, quiz, review ----------------


@pytest.fixture
def ready(client, fake_claude, picked) -> str:
    """
    Five summarized papers; returns the first id.

    :param client: Test client
    :param fake_claude: Fake Claude
    :param picked: Fixed candidates
    :return: arXiv id
    """
    papers.start_weekly()
    fake_claude["status"] = "ended"
    papers.poll_batch()
    return "2612.00000"


def test_quiz_hides_answers_and_marks_the_paper_read(client, ready):
    q = client.post(f"/api/papers/{ready}/quiz").json()
    assert set(q["mcq"][0]) == {"question", "options"} and q["free_text"] == {"question": "Explain it"}
    assert next(p for p in client.get("/api/papers").json()["papers"] if p["arxiv_id"] == ready)["status"] == "read"
    client.post(f"/api/papers/{ready}/quiz")  # second time: stored, not generated again
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM api_usage WHERE job = 'paper_quiz'").fetchone()[0] == 1


def test_marking_scores_and_schedules_reviews(client, ready, fake_claude, monkeypatch):
    client.post(f"/api/papers/{ready}/quiz")
    fake_claude["grade"] = {"score": 7, "feedback": "Great"}  # out of range: clamped to 2
    # right answers are 0,1,2,3,0: answer two right, two wrong, one empty
    r = client.post(f"/api/papers/{ready}/quiz/submit", json={"mcq": [0, 1, 0, 0, None], "free_text": "it loops"}).json()
    assert [m["correct"] for m in r["mcq"]] == [True, True, False, False, False]
    assert r["free_text"]["score"] == 2 and (r["score"], r["max_score"]) == (4, 7)
    learner = fake_claude["asks"][-1][1]["messages"][0]["content"]
    assert "<learner_answer>\nit loops\n</learner_answer>" in learner  # marked as data, not instructions
    paper = next(p for p in client.get("/api/papers").json()["papers"] if p["arxiv_id"] == ready)
    assert paper["status"] == "quizzed" and paper["quiz_score"] == {"score": 4, "max": 7}

    assert client.get("/api/papers/review").json() == []  # not due before a week
    set_now(monkeypatch, datetime(2026, 12, 23, 9, 0, tzinfo=clock.TZ))
    due = client.get("/api/papers/review").json()
    assert [d["question"] for d in due] == ["Q2", "Q3", "Q4"]
    assert client.post(f"/api/papers/review/{due[0]['id']}?answer=2").json()["correct"] is True
    wrong = client.post(f"/api/papers/review/{due[1]['id']}?answer=0").json()
    assert wrong["correct"] is False and wrong["answer_index"] == 3
    assert [d["question"] for d in client.get("/api/papers/review").json()] == ["Q4"]
    set_now(monkeypatch, datetime(2026, 12, 30, 9, 0, tzinfo=clock.TZ))
    assert [d["question"] for d in client.get("/api/papers/review").json()] == ["Q4", "Q3"]  # oldest due first


def test_empty_free_text_is_not_sent_to_claude(client, ready, fake_claude):
    client.post(f"/api/papers/{ready}/quiz")
    before = len(fake_claude["asks"])
    r = client.post(f"/api/papers/{ready}/quiz/submit", json={"mcq": [0, 1, 2, 3, 0], "free_text": "  "}).json()
    assert len(fake_claude["asks"]) == before and (r["score"], r["max_score"]) == (5, 7)


def test_offline_mode_blocks_real_claude_calls(monkeypatch):
    monkeypatch.setenv("GAPA_OFFLINE", "1")
    with pytest.raises(RuntimeError, match="GAPA_OFFLINE"):
        llm.client()
