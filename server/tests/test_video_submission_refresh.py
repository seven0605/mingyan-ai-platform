import sqlite3
from server.video_submission import initialize_video_submissions,submission_fingerprint,find_video_submission


def test_replacement_refresh_is_project_and_input_version_scoped():
    with sqlite3.connect(':memory:') as db:
        db.row_factory=sqlite3.Row;initialize_video_submissions(db)
        db.execute('insert into video_batch_holds values(?,?,?,?)',('rejected','project-a','identity mismatch','2026-01-01'))
        fingerprint=submission_fingerprint('boards-v1','assets-v1',[],'chosen-backend','rejected')
        db.execute('insert into video_batch_submissions values(?,?,?,?)',('replacement','project-a',fingerprint,'2026-01-02'))
        assert find_video_submission(db,'project-a','boards-v1','assets-v1',[],'chosen-backend')['batch_id']=='replacement'
        assert find_video_submission(db,'project-b','boards-v1','assets-v1',[],'chosen-backend') is None
        assert find_video_submission(db,'project-a','boards-v1','assets-v2',[],'chosen-backend') is None
        assert find_video_submission(db,'project-a','boards-v2','assets-v1',[],'chosen-backend') is None
        assert find_video_submission(db,'project-a','boards-v1','assets-v1',[],'different-backend') is None
        assert find_video_submission(db,'project-a','boards-v1','assets-v1',[],'chosen-backend','different-origin') is None
