"""Sample blueprints of different shapes, shared by the blueprint tests."""

# Three different shapes: one person over time; many people adding with approvals and limits; a group working together.
SOLO = {"title": "Reading log", "data": {"collections": {"books": {"sharing": "solo", "fields": {
            "title": {"type": "text", "label": "Book", "required": True}, "pages": {"type": "number", "label": "Pages", "min": 1},
            "finished": {"type": "date", "label": "Finished on"}}}}},
        "rules": {"computed": {"total_pages": {"collection": "books", "aggregate": "sum", "field": "pages", "label": "Pages read"},
                               "books_read": {"collection": "books", "aggregate": "count", "label": "Books"}}},
        "screens": [{"id": "home", "title": "My reading", "for": ["owner"], "parts": [
            {"type": "summary", "computed": ["books_read", "total_pages"]}, {"type": "form", "collection": "books"},
            {"type": "list", "collection": "books", "sort": {"field": "finished", "desc": True}}]}],
        "schedules": [{"when": {"every": "week", "day": "sunday", "at": "19:00"}, "do": {"action": "notify", "who": "owner", "message": "Log what you read this week."}}]}

COLLECT = {"title": "Equipment requests", "data": {"collections": {"requests": {"sharing": "collect", "fields": {
            "item": {"type": "choice", "label": "Item", "options": ["Laptop", "Projector", "Camera"], "required": True},
            "why": {"type": "long_text", "label": "What for?"},
            "status": {"type": "choice", "label": "Status", "options": ["Pending", "Approved", "Rejected"]}}}}},
           "rules": {"limits": [{"collection": "requests", "max_per_person": 2}, {"collection": "requests", "per_option": {"field": "item", "places": {"Projector": 3}}}],
                     "states": [{"collection": "requests", "field": "status", "start": "Pending",
                                 "moves": [{"from": "Pending", "to": "Approved", "who": "editor"}, {"from": "Pending", "to": "Rejected", "who": "editor"}]}],
                     "computed": {"by_item": {"collection": "requests", "aggregate": "count", "group_by": "item", "label": "Requests per item"}}},
           "screens": [{"id": "ask", "title": "Request", "for": ["submitter", "owner", "editor"], "parts": [{"type": "form", "collection": "requests", "fields": ["item", "why"]},
                                                                                                    {"type": "list", "collection": "requests"}]},
                       {"id": "manage", "title": "All requests", "for": ["owner", "editor"], "parts": [{"type": "board", "collection": "requests", "group_by": "status"},
                                                                                                      {"type": "chart", "computed": "by_item", "chart": "bar"}]}],
           "schedules": [{"when": {"on": "changed", "collection": "requests", "if": {"field": "status", "op": "!=", "value": "Pending"}},
                          "do": {"action": "notify", "who": "record_owner", "message": "Your request was updated."}}]}

GROUP = {"title": "Team tasks", "data": {"collections": {
            "tasks": {"sharing": "shared", "fields": {"what": {"type": "text", "label": "Task", "required": True},
                                                      "due": {"type": "date", "label": "Due"},
                                                      "stage": {"type": "choice", "label": "Stage", "options": ["To do", "Doing", "Done"]},
                                                      "owner": {"type": "person", "label": "Who"}}},
            "notes": {"sharing": "announce", "fields": {"text": {"type": "long_text", "label": "Note", "required": True}}}}},
         "rules": {"checks": [{"collection": "tasks", "must": {"field": "what", "op": "not_empty"}, "message": "Say what the task is."}],
                   "computed": {"done": {"collection": "tasks", "aggregate": "count", "where": {"field": "stage", "op": "=", "value": "Done"}, "label": "Done"}}},
         "screens": [{"id": "board", "title": "Board", "parts": [{"type": "summary", "computed": ["done"]}, {"type": "board", "collection": "tasks", "group_by": "stage"},
                                                                 {"type": "form", "collection": "tasks"}, {"type": "list", "collection": "notes"}]},
                     {"id": "cal", "title": "Calendar", "parts": [{"type": "calendar", "collection": "tasks", "date_field": "due"}]},
                     {"id": "post", "title": "Post a note", "for": ["owner", "editor"], "parts": [{"type": "form", "collection": "notes"}]}],
         "schedules": [{"when": {"every": "day", "at": "08:30"}, "do": {"action": "notify", "who": "members", "message": "Today's tasks are on the board."}}]}

