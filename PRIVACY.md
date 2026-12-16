# Privacy

GAPA is a personal assistant that one person runs for themselves, on their own server. It has no other users.

**Google Drive backup.** The server stores encrypted backups of its own data in its owner's Google Drive, through
rclone. It asks Google only for the `drive.file` permission, which lets it see and change only the files it
created itself. It can't see anything else in the Drive. The backups are encrypted (restic) before they leave the
server, so Google stores only unreadable files.

**No data is shared** with anyone, and nothing is used for advertising or analytics. To revoke the access at any
time, remove the app at https://myaccount.google.com/permissions.

Questions: open an issue at https://github.com/giorgosskoul/gapa/issues.
