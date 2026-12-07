"""The review page on the public host (plan 109, 3.9): approvers sign in, see and decide proposals.

``app.build_review_routes`` builds the routes; ``auth`` holds the sign-in and the approver check;
``render`` builds the escaped HTML. Only this package uses the ``kh_review`` pool.
"""
