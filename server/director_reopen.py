"""Use one adopted episode as read-only context for a single alternate shot group."""
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from server.director_skills import SkillStamp
from server.storyboard_revisions import board_version


class ReopenGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    episodeNumber: int = Field(gt=0)
    groupIndex: int = Field(gt=0)
    expectedContentVersion: str = Field(pattern=r"^[0-9a-f]{64}$")
    screenplayUpdatedAt: str = Field(min_length=1)


class ApplyGroup(ReopenGroup):
    id: str
    revision: int = Field(gt=0)
    version: int = Field(gt=1)


def reopen_context(db, pid, request, Board, Plan, prepare, validate):
    n, i = request.episodeNumber, request.groupIndex
    row = db.execute("SELECT * FROM project_storyboards WHERE project_id=? AND episode_number=?", (pid,n)).fetchone()
    if (not row or board_version(row) != request.expectedContentVersion
            or row["screenplay_updated_at"] != request.screenplayUpdatedAt):
        raise HTTPException(409, "本集分镜或剧本已变化，请刷新核对，未开始重拍。")
    try:
        board = Board.model_validate_json(row["payload"])
        skill = SkillStamp.model_validate(board.directorSkill)
        if (board.segmentationVersion != "semantic-v2" or board.episodeNumber != n
                or i > len(board.groups) or board.groups[i-1].index != i
                or row["model"].startswith("local-screenplay-compiler") or row["fps"] != 24
                or skill.builtin == skill.id.startswith("user-")):
            raise ValueError
        if board.groups[i-1].authoredAssetIds is not None:
            raise HTTPException(409, "本组已指定素材绑定，请使用编辑功能保留原绑定。")
        plan = Plan(screenplayUpdatedAt=request.screenplayUpdatedAt, versions={n:row["updated_at"]},
                    episodes=[n], expectedBoardVersions={n:request.expectedContentVersion},
                    skillId=skill.id, skillVersion=skill.version, targetModel=row["target_model"],
                    aspectRatio=row["aspect_ratio"])
        # No credentials, request or private rule text are needed to prepare a comparison.
        summary, episodes, groups, rule = prepare(db, pid, plan, check_only=True)
        if rule and rule[0] != skill.model_dump():
            raise ValueError
        if row["total_seconds"] != episodes[n].estimatedSeconds:
            raise ValueError
        validate(board, episodes[n], groups[str(n)])
    except ValueError:
        raise HTTPException(409, "本集与当前导演分镜格式或剧本时间轴不一致，已保留原版。") from None
    summary.update(skillName=skill.name, retakeGroup=i, done=summary["total"],
                   boards={str(n):board.model_dump()}, originalEdited=board.editedPromptIndices)
    return summary


def selected_group(state, request, row, Board):
    """Reconstruct the result from the current published row, never an entire candidate."""
    n, i = request.episodeNumber, request.groupIndex
    mismatch = HTTPException(409, "原分镜或所选拍法已变化，请重新核对。")
    if (not row or state.get("retakeGroup") != i or state["plan"]["episodes"] != [n]
            or board_version(row) != request.expectedContentVersion
            or row["screenplay_updated_at"] != request.screenplayUpdatedAt):
        raise mismatch
    take = state.get("takes", {}).get(f"{n}/{i}")
    if not take or request.version != take["active"] or request.version > len(take["versions"]):
        raise mismatch
    original = Board.model_validate_json(row["payload"])
    if original.groups[i-1].model_dump() != take["versions"][0]["group"]:
        raise mismatch
    selected = take["versions"][request.version-1]["group"]
    if selected == take["versions"][0]["group"]:
        raise HTTPException(409, "所选拍法与原版相同，无需替换。")
    output = original.model_dump()
    output["groups"][i-1] = selected
    output["editedPromptIndices"] = [k for k in original.editedPromptIndices if k != i]
    expected = Board.model_validate(output)
    if expected.model_dump() != state["boards"][str(n)]:
        raise mismatch
    return expected
