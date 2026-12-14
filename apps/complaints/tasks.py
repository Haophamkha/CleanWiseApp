from celery import shared_task


@shared_task
def check_complaint_deadlines_task():
    from .sla import check_all
    return check_all()
