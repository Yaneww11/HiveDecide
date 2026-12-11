from django.http import HttpRequest
from ninja import Router, Status

from hive_decide.apps.decisions.models import Submission
from hive_decide.apps.decisions.schemas import (
    CoordinatorTaskOut,
    IterationSummaryOut,
    JoinCodeOut,
    JoinIn,
    LeaderChoiceIn,
    LeaderIterationOut,
    MatrixIn,
    MatrixOut,
    ObserverIterationOut,
    ParticipantIterationOut,
    ParticipantOut,
    ParticipantTaskOut,
    PreviewOut,
    ResultOut,
    SubmissionOut,
    TaskCreateIn,
    TaskSummaryOut,
    TaskUpdateIn,
    WeightsIn,
)
from hive_decide.apps.decisions.services import drafts, iterations, results
from hive_decide.apps.decisions.services.task_detail import TaskDetail

tasks_router = Router(tags=["tasks"])

# Every column the participant view shows; the computed fields come from the service.
TASK_FIELDS = tuple(
    field
    for field in ParticipantTaskOut.model_fields
    if field not in ("matrix", "current_iteration")
)


def submission_out(submission: Submission) -> SubmissionOut:
    """The stored results (`Computation.results`) next to the submission's own fields."""
    return SubmissionOut(
        id=submission.pk,
        iteration=submission.iteration.number,
        entered_weights=submission.entered_weights,
        submitted_at=submission.submitted_at,
        **submission.results,
    )


def task_out(detail: TaskDetail) -> CoordinatorTaskOut | ParticipantTaskOut:
    """Build the caller's view: only the coordinator sees the join code and `is_participant`."""
    fields = {field: getattr(detail.task, field) for field in TASK_FIELDS}
    fields["matrix"] = detail.matrix
    fields["current_iteration"] = detail.current_iteration
    if detail.is_coordinator:
        return CoordinatorTaskOut(
            **fields, join_code=detail.task.join_code, is_participant=detail.is_participant
        )
    return ParticipantTaskOut(**fields)


@tasks_router.post("", response={201: CoordinatorTaskOut})
def create_task(request: HttpRequest, payload: TaskCreateIn):
    detail = drafts.create_task(request.auth, payload.name, payload.group_method)
    return Status(201, task_out(detail))


@tasks_router.get("", response=list[TaskSummaryOut])
def list_tasks(request: HttpRequest):
    return drafts.list_tasks(request.auth)


@tasks_router.post("/join", response=CoordinatorTaskOut | ParticipantTaskOut)
def join_task(request: HttpRequest, payload: JoinIn):
    return task_out(drafts.join_task(request.auth, payload.code))


@tasks_router.get("/{int:task_id}", response=CoordinatorTaskOut | ParticipantTaskOut)
def get_task(request: HttpRequest, task_id: int):
    return task_out(drafts.get_task(request.auth, task_id))


@tasks_router.patch("/{int:task_id}", response=CoordinatorTaskOut)
def update_task(request: HttpRequest, task_id: int, payload: TaskUpdateIn):
    changes = payload.model_dump(exclude_unset=True)
    return task_out(drafts.update_task(request.auth, task_id, changes))


@tasks_router.delete("/{int:task_id}", response={204: None})
def delete_task(request: HttpRequest, task_id: int):
    drafts.delete_task(request.auth, task_id)
    return Status(204, None)


@tasks_router.put("/{int:task_id}/matrix", response=MatrixOut)
def replace_matrix(request: HttpRequest, task_id: int, payload: MatrixIn):
    return drafts.replace_matrix(
        request.auth,
        task_id,
        alternatives=[alternative.name for alternative in payload.alternatives],
        criteria=[(criterion.name, criterion.direction) for criterion in payload.criteria],
        scores=payload.scores,
    )


@tasks_router.get("/{int:task_id}/participants", response=list[ParticipantOut])
def list_participants(request: HttpRequest, task_id: int):
    return drafts.list_participants(request.auth, task_id)


@tasks_router.delete("/{int:task_id}/participants/{int:participant_id}", response={204: None})
def remove_participant(request: HttpRequest, task_id: int, participant_id: int):
    drafts.remove_participant(request.auth, task_id, participant_id)
    return Status(204, None)


@tasks_router.post("/{int:task_id}/join-code", response=JoinCodeOut)
def replace_join_code(request: HttpRequest, task_id: int):
    return {"join_code": drafts.replace_join_code(request.auth, task_id)}


@tasks_router.post("/{int:task_id}/start", response=CoordinatorTaskOut)
def start_task(request: HttpRequest, task_id: int):
    return task_out(iterations.start_task(request.auth, task_id))


@tasks_router.post("/{int:task_id}/cancel", response=CoordinatorTaskOut)
def cancel_task(request: HttpRequest, task_id: int):
    return task_out(iterations.cancel_task(request.auth, task_id))


@tasks_router.post("/{int:task_id}/preview", response=PreviewOut)
def preview(request: HttpRequest, task_id: int, payload: WeightsIn):
    return iterations.preview(request.auth, task_id, payload.model_dump(exclude_unset=True))


@tasks_router.post("/{int:task_id}/submission", response={201: SubmissionOut})
def submit(request: HttpRequest, task_id: int, payload: WeightsIn):
    submission = iterations.submit(request.auth, task_id, payload.model_dump(exclude_unset=True))
    return Status(201, submission_out(submission))


@tasks_router.get("/{int:task_id}/iterations", response=list[IterationSummaryOut])
def list_iterations(request: HttpRequest, task_id: int):
    return iterations.history(request.auth, task_id)


# The schema of each view; the service picks the view from the caller's role.
ITERATION_SCHEMAS = {
    iterations.IterationRole.PARTICIPANT: ParticipantIterationOut,
    iterations.IterationRole.LEADER: LeaderIterationOut,
    iterations.IterationRole.OBSERVER: ObserverIterationOut,
}


@tasks_router.get(
    "/{int:task_id}/iterations/{int:number}",
    response=LeaderIterationOut | ParticipantIterationOut | ObserverIterationOut,
)
def get_iteration(request: HttpRequest, task_id: int, number: int):
    view = iterations.iteration_view(request.auth, task_id, number)
    return ITERATION_SCHEMAS[view.role](**view.body)


@tasks_router.post(
    "/{int:task_id}/iterations/{int:number}/leader-choice", response=CoordinatorTaskOut
)
def leader_choice(request: HttpRequest, task_id: int, number: int, payload: LeaderChoiceIn):
    detail = results.choose(
        request.auth,
        task_id,
        number,
        payload.source,
        payload.submission_id,
        payload.decision,
    )
    return task_out(detail)


@tasks_router.get("/{int:task_id}/result", response=ResultOut)
def final_result(request: HttpRequest, task_id: int):
    return results.final_result(request.auth, task_id)
