# Examples

Two examples: the first is a real built-in platform page; the second is a business page (with illustrative class and metric names) showing how to fill the template.

## Example 1: Task Triggers (real platform page)

Page: task list on the left; selected task summary, edit form, and "Run now" button on the right.

### Projections

| Block | Base component | Data source | Read and params | Config | Inputs | Outputs & operations |
| --- | --- | --- | --- | --- | --- | --- |
| Task list | `ObjectList` | Class: Task Trigger | List all | None | Selected task | Output: selected task |
| Task summary | `ObjectSummary` | One object: incoming task | Read record | Show app, settings, status, next run | Task | None |
| Task form | `ObjectForm` | One object: incoming task | Read owner form | None | Task | Operation: save |
| Run now | `OperationButton` | Operation: run now | Read operation description | None | Task | Operation: run now |

None of the four base components mentions "Task Trigger". Bind another source and the same `ObjectList` becomes a "Metrics list".

### Panel

| Item | Content |
| --- | --- |
| Members | The four projections above |
| Layout | Task list on the left; summary, form, and button stacked on the right (shown only when a task is selected) |
| State | `selectedTask`: object (Task Trigger), not user-persisted, deep-linkable, external |
| Wiring | List output writes `selectedTask`; summary, form, and button inputs read it |
| Events | None |

Zero lines of fetch, save, or execution code exist in the panel.

### Moved to capability layer

| Former UI logic | Target capability |
| --- | --- |
| What "Run now" executes | Owner operation on Task Trigger |
| Form fields and validation | Owner-supplied form description |

### Entries

Two applications share this single panel with separate paths, menu labels, and admission rules; updating the panel updates both.

## Example 2: Course Management (illustrative)

Original page: term selector at top; course list on left filterable by department; selected course details, enrollment trend chart, enrolled students table, and a "Cancel course" button whose UI code mutated course status, invalidated enrollments, and sent notifications.

### Projections

| Block | Base component | Data source | Read and params | Config | Inputs | Outputs & operations |
| --- | --- | --- | --- | --- | --- | --- |
| Course list | `ObjectList` | Class: Course | Query (`term`, `department`) | Show name, teacher, credits | `term`, `department`, `selected` | Output: `selected` |
| Department filter | `ReferencePicker` | Class: Department | Options | None | Current department | Output: selected department |
| Course info | `ObjectSummary` | One object: course | Read record | Show name, teacher, credits, status | Course | None |
| Enrollment trend | `MetricChart` | MetricView: Enrollment Count | Result (`course`, `term`) | Line chart | `course`, `term` | None |
| Enrolled students | `ObjectList` | Class: Enrollment | Query (`course`) | Show student ID, name, time | Course | None |
| Cancel course | `OperationButton` | Action: Cancel Course | Operation description | None | Course | Operation: cancel course |

### Panel

| Item | Content |
| --- | --- |
| Members | The six projections above |
| Layout | Department filter row on top; course list on left; info, trend, student list, and cancel button stacked on right (visible when a course is selected) |
| State | `term`: scalar, deep-linkable, external (passed in). `department`: object, user-persisted, deep-linkable. `selected`: object, deep-linkable, external |
| Wiring | Department filter writes `department`; course list reads `term`/`department` and writes `selected`; right-side members read `selected` |
| Events | None |

### Moved to capability layer

| Former UI logic | Target capability | Notes |
| --- | --- | --- |
| Cancel course, void enrollments, notify | Action "Cancel Course" | Input: course; mutates course and enrollments; UI only triggers it |
| Counting enrollments for the trend chart | MetricView "Enrollment Count" | Params: `course`, `term` |
| Who may cancel a course | Permission rule on the Action | Never checked in button UI code |

### Application and entry

| Entry path | Panel | Wired panel inputs | Menu label | Admission |
| --- | --- | --- | --- | --- |
| `/applications/<app-id>/courses` | Course Management | `term`: from frame's `currentTerm` | Courses | Not opened to the domain at first publication; granted to the "registrar" role in a permission policy |

`currentTerm` is shared app-wide on the application frame panel (deep-linkable) and passed into Course Management via entry inputs so shared links preserve the exact same term.

### Custom components

None needed: list, summary, chart, reference picker, and button are all official SDK components.
