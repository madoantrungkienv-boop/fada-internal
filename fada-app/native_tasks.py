from contextlib import closing
from portal import ORIGIN, ROOT, db
from native_gateway import GatewayError, master
from work_database import Database


def sync(port):
    with closing(db()) as conn, conn:
        if isinstance(conn, Database):
            return
        jobs = conn.execute("""SELECT j.id,j.title,p.native_team_id FROM jobs j JOIN projects p ON p.id=j.project_id
                               WHERE p.native_team_id IS NOT NULL AND j.native_task_id IS NULL
                               AND j.status NOT IN ('Hoàn thành','Đã duyệt') LIMIT 15""").fetchall()
        if not jobs:
            return
        with master(ROOT,port) as goclaw:
            for job in jobs:
                team=job['native_team_id']
                link=ORIGIN+'/job/'+job['id']
                listed=goclaw.call('teams.tasks.list',{'teamId':team,'limit':150}).get('tasks') or []
                task=next((t for t in listed if t.get('description')==link),None)
                if task is None:
                    task=goclaw.call('teams.tasks.create',{'teamId':team,'subject':job['title'],
                       'description':link,'taskType':'fada-human'})['task']
                conn.execute('UPDATE jobs SET native_task_id=?,native_task_code=? WHERE id=? AND native_task_id IS NULL',
                             (task['id'],task['identifier'],job['id']))
                conn.commit()
