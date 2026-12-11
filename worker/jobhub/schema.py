"""Google Sheet tabs and headers: single source of truth for the DB layout."""

TABS: dict[str, list[str]] = {
    "SearchProfiles": ["profile", "active", "location", "title", "jobType", "postedWithin", "companiesTab",
                       "minExp", "maxExp", "minScore", "maxScore", "promptCode", "geoId", "notes", "contactsTab"],
    "Prompts": ["promptCode", "prompt"],
    "Discovered Companies": ["company", "slug", "profile", "needsRecruiters", "foundAt", "notes"],
    "Jobs": ["jobId", "profile", "title", "company", "linkedinCompanyId", "location", "url", "score",
             "status", "isPriority", "applied", "appliedAt", "foundAt", "notes", "mailStatus", "tailoredUrl", "tailoredFileId", "tailoredAt", "atsMatch",
             "tailorNote", "missingSkills", "approvedSkills", "tailorRedo"],
    "JD": ["jobId", "description"],
    "Contacts": ["recruiterId", "name", "title", "company", "linkedinCompanyId", "linkedinUrl", "email",
                 "emailStatus", "enrichStatus", "enrichmentId", "isRelevant", "hold", "lane", "addedAt", "notes"],
    "Outreach": ["outreachId", "recruiterId", "company", "lane", "jobId", "state", "step", "nextDueDate",
                 "threadId", "subject", "lastSentAt", "endReason", "recruiterName", "email", "role", "jobUrl",
                 "templateCode", "draftId", "lastMessageId", "body", "createdAt", "note"],
    "MailLog": ["logId", "at", "outreachId", "recruiterId", "jobId", "templateCode", "kind", "email",
                "threadId", "messageId", "draftId", "delivery", "note"],
    "Queue": ["queueId", "createdAt", "action", "outreachId", "templateCode", "status", "result", "doneAt"],
    "Templates": ["templateCode", "lane", "subject", "body", "attachResume", "notes"],
    "Config": ["setting", "value", "notes"],
    "Resume": ["text"],
}

# Queue.action values: DRAFT, SEND.  Queue.status: PENDING, DONE, FAILED.
# Jobs.status: NEW, HIGH, LOW, APPLIED, SKIPPED, EXPIRED.
