from app.api.task.views import (
    Action, CallTask, Dashboard, DetailLog, Events, Groups, Placement, ResourcePeak, Schedule, State,
    SystemLogs, TaskIds, TaskLogDetail, TaskLogs,
)


def task_api(api):
    api.add_resource(Dashboard, '/dashboard')
    api.add_resource(ResourcePeak, '/resource-peak')
    api.add_resource(State, '/state')
    api.add_resource(Placement, '/placement')
    api.add_resource(Schedule, '/schedule')
    api.add_resource(Events, '/events')
    api.add_resource(Action, '/editTask')
    api.add_resource(TaskLogs, '/taskLogs')
    api.add_resource(TaskLogDetail, '/taskLogDetail')
    api.add_resource(SystemLogs, '/systemLogs')
    api.add_resource(TaskIds, '/taskids')
    api.add_resource(Groups, '/groups')
    api.add_resource(TaskIds, '/systemids', endpoint='systemids')
    api.add_resource(DetailLog, '/logview')
    api.add_resource(CallTask, '/call_task')
