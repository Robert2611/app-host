import time

from app_host.jobs import JobFailed, Jobs


def wait(jobs, job_id):
    for _ in range(200):
        job = jobs.get(job_id)
        if job["status"] != "running":
            return job
        time.sleep(0.01)
    raise AssertionError("job did not end")


def test_done_with_steps_and_result():
    jobs = Jobs()

    def work(progress):
        progress("Schritt 1")
        progress("Schritt 2")
        return {"message": "fertig"}

    job = wait(jobs, jobs.start("backup", "brau-app", work).id)
    assert job["status"] == "done"
    assert job["steps"] == ["Schritt 1", "Schritt 2"]
    assert job["result"] == {"message": "fertig"}
    assert job["finished_at"] is not None


def test_expected_failure():
    jobs = Jobs()

    def work(progress):
        raise JobFailed("Geht nicht.", result={"needs_settings": []}, output="log")

    job = wait(jobs, jobs.start("update", "brau-app", work).id)
    assert (job["status"], job["error"], job["result"], job["output"]) == ("failed", "Geht nicht.", {"needs_settings": []}, "log")


def test_unexpected_failure_ends_the_job():
    jobs = Jobs()
    job = wait(jobs, jobs.start("update", "brau-app", lambda progress: 1 / 0).id)
    assert job["status"] == "failed"
    assert "ZeroDivisionError" in job["error"]


def test_running_for_an_app():
    jobs = Jobs()
    release = []
    job = jobs.start("backup", "brau-app", lambda progress: release.append(1) or time.sleep(0.2))
    assert jobs.running_for("brau-app")["id"] == job.id
    assert jobs.running_for("other") is None
    wait(jobs, job.id)
    assert jobs.running_for("brau-app") is None


def test_unknown_job():
    assert Jobs().get("99") is None
