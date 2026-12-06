"""Offline demo data seeder (works without a Gemini API key)."""

from __future__ import annotations

from datetime import date, timedelta

from db import Database
from models import ExtractedTask, TranscriptTurn


def load_demo_data(db: Database) -> dict[str, int]:
    """Seed five sample meetings, transcripts, tasks, and upcoming events idempotently."""
    today = date.today()
    overdue_date = (today - timedelta(days=3)).isoformat()
    overdue_d1 = (today - timedelta(days=1)).isoformat()
    upcoming_d2 = (today + timedelta(days=2)).isoformat()
    upcoming_d4 = (today + timedelta(days=4)).isoformat()
    upcoming_d5 = (today + timedelta(days=5)).isoformat()
    upcoming_d6 = (today + timedelta(days=6)).isoformat()
    event_date_1 = (today + timedelta(days=2)).isoformat()
    event_date_2 = (today + timedelta(days=7)).isoformat()
    event_date_3 = (today + timedelta(days=10)).isoformat()

    mtg1_date = (today - timedelta(days=5)).isoformat()
    mtg2_date = (today - timedelta(days=4)).isoformat()
    mtg3_date = (today - timedelta(days=2)).isoformat()
    mtg4_date = (today - timedelta(days=1)).isoformat()
    mtg5_date = today.isoformat()

    # Meeting 1: Q4 Product & Budget Sync (keeps Speaker 0/1 so speaker rename is easy to demo)
    m1_id = "demo_mtg_01"
    db.create_or_reuse_meeting(
        title="Q4 Product & Budget Sync",
        meeting_date=mtg1_date,
        duration_sec=195.0,
        meeting_id=m1_id,
    )
    m1_turns = [
        TranscriptTurn(
            segment_id=f"{m1_id}_seg_0000",
            meeting_id=m1_id,
            turn_index=0,
            speaker_label="Speaker 0",
            start_sec=4.0,
            end_sec=19.0,
            text="Thanks everyone for joining. Let's finalize the Q4 launch checklist and budget sign-off today.",
        ),
        TranscriptTurn(
            segment_id=f"{m1_id}_seg_0001",
            meeting_id=m1_id,
            turn_index=1,
            speaker_label="Speaker 1",
            start_sec=21.0,
            end_sec=42.0,
            text="The staging environment is stable. Rahul, can you send the updated Q4 budget deck to finance before Friday?",
        ),
        TranscriptTurn(
            segment_id=f"{m1_id}_seg_0002",
            meeting_id=m1_id,
            turn_index=2,
            speaker_label="Rahul",
            start_sec=44.0,
            end_sec=63.0,
            text="Sure, I will send the budget deck to finance. Also, Priya, please publish the API migration guide once you get a chance.",
        ),
        TranscriptTurn(
            segment_id=f"{m1_id}_seg_0003",
            meeting_id=m1_id,
            turn_index=3,
            speaker_label="Speaker 0",
            start_sec=65.0,
            end_sec=88.0,
            text="Great. We also agreed to freeze new feature merges after Thursday so QA can complete regression testing.",
        ),
    ]
    db.replace_meeting_transcript(m1_id, m1_turns)
    db.replace_meeting_tasks(
        m1_id,
        [
            ExtractedTask(
                description="Send the updated Q4 budget deck to finance",
                assignee="Rahul",
                due_date=overdue_date,
                source_segment_id=f"{m1_id}_seg_0001",
            ),
            ExtractedTask(
                description="Publish the API migration guide",
                assignee="Priya",
                due_date=None,
                source_segment_id=f"{m1_id}_seg_0002",
            ),
            ExtractedTask(
                description="Complete QA staging environment smoke check",
                assignee="Ananya",
                due_date=mtg1_date,
                source_segment_id=f"{m1_id}_seg_0001",
            ),
        ],
    )
    db.update_meeting_insights(
        meeting_id=m1_id,
        summary=(
            "The team reviewed Q4 launch readiness, confirmed staging stability, and assigned "
            "the finance budget deck to Rahul and the API migration guide to Priya."
        ),
        key_decisions=[
            "Freeze new feature merges after Thursday for QA regression testing.",
            "Proceed with Q4 launch checklist using the current staging build.",
        ],
        processing_status="completed",
    )

    # Meeting 2: Mobile App Redesign & Accessibility Audit
    m2_id = "demo_mtg_02"
    db.create_or_reuse_meeting(
        title="Mobile App Redesign & Accessibility Audit",
        meeting_date=mtg2_date,
        duration_sec=165.0,
        meeting_id=m2_id,
    )
    m2_turns = [
        TranscriptTurn(
            segment_id=f"{m2_id}_seg_0000",
            meeting_id=m2_id,
            turn_index=0,
            speaker_label="Priya",
            start_sec=5.0,
            end_sec=26.0,
            text="I finished the updated spacing tokens and light-mode card polish in Figma. Contrast ratios now pass WCAG AA across every screen.",
        ),
        TranscriptTurn(
            segment_id=f"{m2_id}_seg_0001",
            meeting_id=m2_id,
            turn_index=1,
            speaker_label="Vikram",
            start_sec=28.0,
            end_sec=50.0,
            text="Awesome. On iOS, VoiceOver still skips the confirmation total on the checkout sheet. I will fix those accessibility labels this week.",
        ),
        TranscriptTurn(
            segment_id=f"{m2_id}_seg_0002",
            meeting_id=m2_id,
            turn_index=2,
            speaker_label="Neha",
            start_sec=52.0,
            end_sec=76.0,
            text="Once Vikram merges the accessibility labels, QA will re-run the TalkBack and VoiceOver sweep before the Friday release cut.",
        ),
    ]
    db.replace_meeting_transcript(m2_id, m2_turns)
    db.replace_meeting_tasks(
        m2_id,
        [
            ExtractedTask(
                description="Fix VoiceOver accessibility labels on the checkout screen",
                assignee="Vikram",
                due_date=upcoming_d2,
                source_segment_id=f"{m2_id}_seg_0001",
            ),
            ExtractedTask(
                description="Share final Figma spacing tokens with mobile engineering",
                assignee="Priya",
                due_date=mtg2_date,
                source_segment_id=f"{m2_id}_seg_0000",
            ),
        ],
    )
    db.update_meeting_insights(
        meeting_id=m2_id,
        summary=(
            "Priya delivered WCAG AA Figma spacing tokens for the mobile redesign, while Vikram "
            "took ownership of fixing VoiceOver checkout labels ahead of Neha's QA sweep."
        ),
        key_decisions=[
            "Standardize all mobile screens on the new WCAG AA light-mode spacing tokens.",
            "Require VoiceOver and TalkBack sign-off before Friday's release branch cut.",
        ],
        processing_status="completed",
    )

    # Meeting 3: Infrastructure Cost & Latency Optimization
    m3_id = "demo_mtg_03"
    db.create_or_reuse_meeting(
        title="Infrastructure Cost & Latency Optimization",
        meeting_date=mtg3_date,
        duration_sec=210.0,
        meeting_id=m3_id,
    )
    m3_turns = [
        TranscriptTurn(
            segment_id=f"{m3_id}_seg_0000",
            meeting_id=m3_id,
            turn_index=0,
            speaker_label="Ananya",
            start_sec=6.0,
            end_sec=29.0,
            text="After tuning our Redis read-through cache, cache hit rate jumped from 68 percent to 91 percent and p95 API latency fell from 420ms to 165ms.",
        ),
        TranscriptTurn(
            segment_id=f"{m3_id}_seg_0001",
            meeting_id=m3_id,
            turn_index=1,
            speaker_label="Rahul",
            start_sec=31.0,
            end_sec=56.0,
            text="That also cut primary database CPU in half. I will write up the Redis cache invalidation TTL guidelines for the backend team.",
        ),
        TranscriptTurn(
            segment_id=f"{m3_id}_seg_0002",
            meeting_id=m3_id,
            turn_index=2,
            speaker_label="Ananya",
            start_sec=58.0,
            end_sec=82.0,
            text="Sounds good. I'll also enable Postgres read-replica autoscaling in production before next week's traffic spike.",
        ),
    ]
    db.replace_meeting_transcript(m3_id, m3_turns)
    db.replace_meeting_tasks(
        m3_id,
        [
            ExtractedTask(
                description="Enable Postgres read-replica autoscaling in production",
                assignee="Ananya",
                due_date=upcoming_d5,
                source_segment_id=f"{m3_id}_seg_0002",
            ),
            ExtractedTask(
                description="Document Redis cache invalidation TTL guidelines",
                assignee="Rahul",
                due_date=None,
                source_segment_id=f"{m3_id}_seg_0001",
            ),
            ExtractedTask(
                description="Audit staging SSL certificate renewal",
                assignee="Ananya",
                due_date=overdue_d1,
                source_segment_id=f"{m3_id}_seg_0000",
            ),
        ],
    )
    db.update_meeting_insights(
        meeting_id=m3_id,
        summary=(
            "Ananya reported that Redis caching improved hit rates to 91% and reduced p95 latency "
            "to 165ms; the team planned Postgres read-replica autoscaling and TTL documentation."
        ),
        key_decisions=[
            "Keep the 91% Redis read-through cache configuration in production.",
            "Enable Postgres read-replica autoscaling prior to next week's traffic campaign.",
        ],
        processing_status="completed",
    )

    # Meeting 4: Customer Onboarding & Analytics Review
    m4_id = "demo_mtg_04"
    db.create_or_reuse_meeting(
        title="Customer Onboarding & Analytics Review",
        meeting_date=mtg4_date,
        duration_sec=142.0,
        meeting_id=m4_id,
    )
    m4_turns = [
        TranscriptTurn(
            segment_id=f"{m4_id}_seg_0000",
            meeting_id=m4_id,
            turn_index=0,
            speaker_label="Priya",
            start_sec=3.0,
            end_sec=24.0,
            text="Our enterprise onboarding time dropped by 22 percent this month, mainly because of the new self-serve SSO wizard.",
        ),
        TranscriptTurn(
            segment_id=f"{m4_id}_seg_0001",
            meeting_id=m4_id,
            turn_index=1,
            speaker_label="Maya",
            start_sec=26.0,
            end_sec=51.0,
            text="Nice! Rahul, please prepare the customer churn cohort report for next week's leadership review.",
        ),
    ]
    db.replace_meeting_transcript(m4_id, m4_turns)
    db.replace_meeting_tasks(
        m4_id,
        [
            ExtractedTask(
                description="Prepare the customer churn cohort report for leadership review",
                assignee="Rahul",
                due_date=upcoming_d4,
                source_segment_id=f"{m4_id}_seg_0001",
            ),
        ],
    )
    db.update_meeting_insights(
        meeting_id=m4_id,
        summary=(
            "Reviewed onboarding metrics showing a 22% reduction in enterprise setup time "
            "after launching the self-serve SSO wizard, and assigned the churn cohort report."
        ),
        key_decisions=[
            "Highlight the 22% onboarding speedup in the leadership review.",
        ],
        processing_status="completed",
    )

    # Meeting 5: Enterprise Security & SOC2 Readiness
    m5_id = "demo_mtg_05"
    db.create_or_reuse_meeting(
        title="Enterprise Security & SOC2 Readiness",
        meeting_date=mtg5_date,
        duration_sec=180.0,
        meeting_id=m5_id,
    )
    m5_turns = [
        TranscriptTurn(
            segment_id=f"{m5_id}_seg_0000",
            meeting_id=m5_id,
            turn_index=0,
            speaker_label="Maya",
            start_sec=4.0,
            end_sec=25.0,
            text="Our external SOC2 audit kicks off in two weeks. We need automated 90-day API key rotation alerts across all tenant workspaces.",
        ),
        TranscriptTurn(
            segment_id=f"{m5_id}_seg_0001",
            meeting_id=m5_id,
            turn_index=1,
            speaker_label="Ananya",
            start_sec=27.0,
            end_sec=48.0,
            text="I already exported the Q4 SSO audit logs to the compliance bucket, and I can wire up the key-age Prometheus alert this week.",
        ),
        TranscriptTurn(
            segment_id=f"{m5_id}_seg_0002",
            meeting_id=m5_id,
            turn_index=2,
            speaker_label="Neha",
            start_sec=50.0,
            end_sec=74.0,
            text="Let's also run a security tabletop drill next Thursday so support and engineering practice incident escalation.",
        ),
    ]
    db.replace_meeting_transcript(m5_id, m5_turns)
    db.replace_meeting_tasks(
        m5_id,
        [
            ExtractedTask(
                description="Automate 90-day API key rotation alerts",
                assignee="Maya",
                due_date=upcoming_d6,
                source_segment_id=f"{m5_id}_seg_0000",
            ),
            ExtractedTask(
                description="Export Q4 SSO audit logs for external compliance auditor",
                assignee="Ananya",
                due_date=mtg5_date,
                source_segment_id=f"{m5_id}_seg_0001",
            ),
        ],
    )
    db.update_meeting_insights(
        meeting_id=m5_id,
        summary=(
            "Maya, Ananya, and Neha reviewed SOC2 audit readiness, confirmed Q4 SSO audit logs "
            "were exported, and scheduled automated 90-day API key rotation alerts and a tabletop drill."
        ),
        key_decisions=[
            "Enforce 90-day API key rotation alerting ahead of the external SOC2 audit.",
            "Conduct a cross-team security incident tabletop exercise next week.",
        ],
        processing_status="completed",
    )

    # Mark completed tasks consistently across demo meetings
    completed_phrases = ("smoke check", "figma spacing tokens", "sso audit logs")
    for t in db.list_tasks(status="pending"):
        desc_l = t["description"].lower()
        if any(phrase in desc_l for phrase in completed_phrases):
            db.update_task(t["id"], status="completed")

    for mid in (m1_id, m2_id, m3_id, m4_id, m5_id):
        db.update_meeting_status(mid, vector_status="pending")

    # Upcoming events (avoid duplicates by checking existing titles/dates)
    existing_events = {(e["title"], e["event_date"]) for e in db.list_events()}
    added_events = 0
    for title, edate, etime, notes, mid in [
        (
            "Q4 Leadership Review",
            event_date_1,
            "10:30 AM",
            "Present churn cohort report and Q4 launch readiness.",
            m4_id,
        ),
        (
            "Release Freeze & QA Sign-off",
            event_date_2,
            "04:00 PM",
            "Final go/no-go check before production release.",
            m1_id,
        ),
        (
            "Security & SOC2 Tabletop Exercise",
            event_date_3,
            "02:00 PM",
            "Incident escalation drill with Maya, Ananya, and Neha.",
            m5_id,
        ),
    ]:
        if (title, edate) not in existing_events:
            db.add_event(
                title=title,
                event_date=edate,
                event_time=etime,
                notes=notes,
                meeting_id=mid,
            )
            added_events += 1

    return {"meetings": 5, "events_added": added_events}
