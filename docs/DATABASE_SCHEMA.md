# TCP Platform — Database Schema Reference

## Overview

The platform uses **17 tables** in PostgreSQL (or SQLite for development). All tables use auto-incrementing integer primary keys and UTC timestamps.

---

## Tables & Relationships

### 1. `users`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| email | String(255) | Unique, indexed |
| password_hash | String(255) | bcrypt |
| first_name | String(100) | |
| last_name | String(100) | |
| role | String(20) | `intern`, `admin`, `super_admin` |
| admin_request_status | String(20) | `none`, `pending`, `approved`, `rejected` |
| admin_request_reason | Text | |
| admin_requested_at | DateTime | |
| profile_verified | Boolean | |
| bio | Text | |
| github_url | String(255) | Required for submissions |
| linkedin_url | String(255) | |
| credits | Integer | XP points |
| is_active | Boolean | |
| email_verified | Boolean | |
| login_attempts | Integer | Rate limiting |
| locked_until | DateTime | Account lockout |
| last_login | DateTime | |
| created_at | DateTime | |

### 2. `platform_settings`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| key | String(100) | Unique, indexed |
| value | String(500) | |
| label | String(200) | Display name |
| category | String(50) | `general`, `certificate`, `course` |

### 3. `courses`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| title | String(255) | |
| description | Text | |
| video_url | String(500) | YouTube/Vimeo/direct |
| thumbnail_url | String(500) | |
| credits | Integer | XP awarded on completion |
| duration_minutes | Integer | |
| category | String(100) | |
| difficulty | String(20) | `beginner`, `intermediate`, `advanced` |
| is_published | Boolean | |
| order | Integer | Display order |
| created_by | FK → users.id | |

### 4. `course_progress`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| user_id | FK → users.id | |
| course_id | FK → courses.id | |
| watch_percentage | Float | 0-100 |
| completed | Boolean | |
| completed_at | DateTime | |
| credits_awarded | Boolean | Prevent double-award |
| **Unique** | (user_id, course_id) | |

### 5. `course_prerequisites`
| Column | Type | Notes |
|---|---|---|
| course_id | FK → courses.id | Composite PK |
| prerequisite_id | FK → courses.id | Composite PK |

### 6. `course_assignments`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| course_id | FK → courses.id | |
| intern_id | FK → users.id | |
| assigned_by | FK → users.id | |
| is_mandatory | Boolean | |
| due_date | DateTime | |
| **Unique** | (course_id, intern_id) | |

### 7. `course_groups`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| title | String(255) | Module/playlist name |
| description | Text | |
| order | Integer | |
| is_published | Boolean | |
| created_by | FK → users.id | |

### 8. `course_group_items`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| group_id | FK → course_groups.id | |
| course_id | FK → courses.id | |
| position | Integer | Order within group |
| **Unique** | (group_id, course_id) | |

### 9. `tasks`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| title | String(255) | |
| description | Text | |
| intern_id | FK → users.id | Indexed |
| assigned_by | FK → users.id | |
| credits | Integer | |
| priority | String(20) | `normal`, `high`, `urgent` |
| status | String(20) | `pending`, `in_progress`, `completed`, `overdue` |
| due_date | DateTime | |
| **Index** | (intern_id, status) | |

### 10. `task_groups`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| title | String(255) | Roadmap name |
| description | Text | |
| intern_id | FK → users.id | |
| assigned_by | FK → users.id | |
| credits | Integer | Awarded when ALL subtasks done |
| priority | String(20) | |
| due_date | DateTime | |

### 11. `subtasks`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| group_id | FK → task_groups.id | |
| title | String(255) | |
| description | Text | |
| position | Integer | |
| status | String(20) | `pending`, `completed` |

### 12. `submissions`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| user_id | FK → users.id | Submitter |
| task_id | FK → tasks.id | |
| github_url | String(500) | |
| notes | Text | |
| status | String(20) | `pending`, `approved`, `rejected` |
| feedback | Text | Admin feedback |
| reviewed_by | FK → users.id | Reviewer |
| **Index** | (user_id, status) | |
| **Index** | (task_id, status) | |

### 13. `contributions`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| user_id | FK → users.id | |
| title | String(255) | |
| description | Text | |
| contribution_type | String(20) | `link`, `file` |
| url | String(500) | |
| file_path | String(500) | |
| status | String(20) | `pending`, `approved`, `rejected` |
| credits_awarded | Integer | |
| reviewed_by | FK → users.id | |

### 14. `messages`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| sender_id | FK → users.id | |
| recipient_id | FK → users.id | |
| subject | String(255) | |
| body | Text | |
| is_read | Boolean | |
| parent_id | FK → messages.id | Threading |
| **Index** | (recipient_id, is_read) | |

### 15. `tickets` + `ticket_replies`
| tickets | | |
|---|---|---|
| id | Integer PK | |
| user_id | FK → users.id | Creator |
| subject | String(255) | |
| priority | String(20) | `low`, `normal`, `high`, `urgent` |
| status | String(20) | `open`, `in_progress`, `resolved`, `closed` |
| assigned_to | FK → users.id | |
| **Index** | (user_id, status) | |

| ticket_replies | | |
|---|---|---|
| id | Integer PK | |
| ticket_id | FK → tickets.id | |
| user_id | FK → users.id | Author |
| body | Text | |

### 16. `certificates`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| user_id | FK → users.id | |
| certificate_number | String(50) | Unique, `TCP-YYYYMM-XXXXXXXX` |
| verification_token | String(100) | Unique, URL-safe |
| status | String(20) | `pending`, `processing`, `issued`, `revoked` |
| issued_at | DateTime | |
| credits_at_issue | Integer | Snapshot |
| courses_at_issue | Integer | Snapshot |
| tasks_at_issue | Integer | Snapshot |

### 17. `queue_entries`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| user_id | FK → users.id | |
| certificate_id | FK → certificates.id | |
| queue_type | String(20) | `standard`, `priority` |
| position | Integer | |
| status | String(20) | `waiting`, `processing`, `completed` |
| payment_status | String(20) | `none`, `pending`, `completed` |
| payment_amount | Float | |

### 18. `notifications`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| user_id | FK → users.id | |
| title | String(255) | |
| message | Text | |
| notification_type | String(50) | See types below |
| link | String(500) | Click-through URL |
| is_read | Boolean | |
| **Index** | (user_id, is_read) | |

**Notification types:** `welcome`, `task_assigned`, `submission_reviewed`, `certificate_issued`, `message_received`, `ticket_update`, `contribution_reviewed`, `credit_awarded`, `info`

### 19. `activity_logs`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| user_id | FK → users.id | |
| action | String(100) | |
| details | Text | |
| ip_address | String(45) | IPv4/IPv6 |

### 20. `announcements`
| Column | Type | Notes |
|---|---|---|
| id | Integer PK | |
| title | String(255) | |
| body | Text | |
| priority | String(20) | `normal`, `important`, `urgent` |
| is_pinned | Boolean | |
| is_published | Boolean | |
| published_by | FK → users.id | |
| expires_at | DateTime | Nullable |

---

## Entity Relationship Summary

```
User ──< CourseProgress >── Course
User ──< CourseAssignment >── Course
User ──< Task ──< Submission
User ──< TaskGroup ──< SubTask
User ──< Contribution
User ──< Message (sender/recipient)
User ──< Ticket ──< TicketReply
User ──< Certificate ──< QueueEntry
User ──< Notification
User ──< ActivityLog
Course ──< CourseGroupItem >── CourseGroup
Course ──< course_prerequisites >── Course
User ──< Announcement (author)
```

---

## Dynamic Settings (platform_settings table)

These are editable from Admin → Settings without restarting the server:

| Key | Default | Description |
|---|---|---|
| `min_credits_for_cert` | 100 | Minimum XP for certificate eligibility |
| `min_courses_for_cert` | 3 | Minimum courses completed |
| `min_tasks_for_cert` | 5 | Minimum tasks completed |
| `standard_queue_days` | 14 | Standard queue wait time |
| `priority_queue_days` | 7 | Priority queue wait time |
| `priority_upgrade_fee` | 10.00 | Fee for queue priority upgrade |
| `platform_name` | TCP Internship Platform | Displayed name |
| `require_profile_for_submission` | true | Require GitHub URL before submitting |
| `course_completion_threshold` | 90 | % watched to mark course complete |
