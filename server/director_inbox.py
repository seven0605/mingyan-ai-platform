"""Read-only director checkpoints for the home screen. No credential or Skill lookups."""
import json

# Even on long shows, never load boards, drafts or take text into the project list.
# Only counts, plan metadata and boolean flags cross the SQLite boundary.
SUMMARY = """
SELECT p.id, s.status, s.updated_at, s.source_updated_at = src.updated_at AS same_source,
       s.plan_updated_at = plan.updated_at AS same_plan,
       CASE WHEN json_valid(r.payload) THEN json_extract(r.payload,
          '$.done', '$.total', '$.counts', '$.plan.episodes', '$.adopted',
          '$.plan.screenplayUpdatedAt', '$.plan.versions', '$.plan.skillId',
          '$.running', '$.taking', '$.retakeGroup') END AS details,
       CASE WHEN json_valid(r.payload) THEN
          CASE WHEN length(json_extract(r.payload,'$.error'))>0 THEN
            CASE WHEN json_type(r.payload,'$.held')='object'
                      OR length(json_extract(r.payload,'$.repairText'))>0 THEN 'review'
                 ELSE 'check' END
               WHEN json_type(r.payload,'$.takeFailures')='object'
                      AND json_extract(r.payload,'$.takeFailures')!='{}' THEN 'take'
          END END AS issue
FROM director_board_runs r
JOIN projects p ON p.id=r.project_id
LEFT JOIN project_screenplays s ON s.project_id=p.id
LEFT JOIN project_sources src ON src.project_id=p.id
LEFT JOIN project_script_plans plan ON plan.project_id=p.id
WHERE NOT EXISTS (SELECT 1 FROM project_trash t WHERE t.project_id=p.id)
ORDER BY p.updated_at DESC, p.id
"""


def checkpoint(row, versions, instance):
    done, total, counts, episodes, adopted, script, original, skill, running, taking, focus = json.loads(row["details"])
    adopted = adopted or []
    if (type(done) is not int or type(total) is not int or not 0 <= done <= total
            or not isinstance(episodes, list) or not 1 <= len(episodes) <= 500
            or not all(type(n) is int and n > 0 for n in episodes)
            or len(set(episodes)) != len(episodes) or not isinstance(adopted, list)
            or not set(adopted) < set(episodes)):
        raise ValueError
    end = 0
    episode = group = None
    changed = False
    for n in episodes:
        count = counts[str(n)]
        if type(count) is not int or count <= 0:
            raise ValueError
        if end <= done < end + count:
            episode, group = n, done - end + 1
        end += count
        if n in adopted:
            if end > done:
                raise ValueError
        elif original[str(n)] != versions.get(n, ""):
            changed = True
    if total != end:
        raise ValueError
    if focus is not None:
        if type(focus) is not int or len(episodes) != 1 or done != total or not 1 <= focus <= total:
            raise ValueError
        episode, group = episodes[0], focus
    issue = row["issue"]
    if running and running != instance:
        state = "interrupted"
    elif running:
        state = "retaking" if taking else "running"
        if taking:
            episode, group = map(int, taking.split("/"))
            if episode not in episodes or not 1 <= group <= counts[str(episode)]:
                raise ValueError
    elif row["status"] != "approved":
        state = "locked"
    elif changed or script != row["updated_at"] or not row["same_source"] or not row["same_plan"]:
        state = "changed"
    elif issue:
        state = issue
    elif focus:
        state = "compare"
    else:
        state = "ready" if done == total else "paused"
    return dict(state=state, done=done, total=total, episode=episode, group=group, adopted=len(adopted),
                skill=skill if skill in ("h8", "a8", "v8") else "custom")


def board_inbox(db, instance):
    db.execute("BEGIN")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='director_board_runs'").fetchone():
        return {}
    versions = {}
    for pid, n, stamp in db.execute("""
        SELECT b.project_id, b.episode_number, b.updated_at FROM project_storyboards b
        JOIN director_board_runs r ON r.project_id=b.project_id
        WHERE NOT EXISTS (SELECT 1 FROM project_trash t WHERE t.project_id=b.project_id)
    """):
        versions.setdefault(pid, {})[n] = stamp
    result = {}
    for row in db.execute(SUMMARY):
        pid = row["id"]
        try:
            result[pid] = checkpoint(row, versions.get(pid, {}), instance)
        except (TypeError, ValueError, KeyError, AttributeError, IndexError, RecursionError):
            result[pid] = dict(state="unavailable")
    return result
