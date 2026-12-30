"""Where other modules add their own checks to a material issue or scrap note.

A check is func(document) -> list of messages. If any check answers, the
document needs the factory manager's approval before it posts. Production will
use this to compare an issue with the job order's planned materials, and
projects to check the stage budget, without this module knowing about them.
"""

_CHECKS = []


def register_check(func):
    if func not in _CHECKS:
        _CHECKS.append(func)
    return func


def approvals_needed(document):
    return [message for check in _CHECKS for message in check(document)]
