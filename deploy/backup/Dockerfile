# The `backup` service of compose.yaml: the database's own pg_dump version and the script
# that runs it daily. Keep the PostgreSQL major version in step with the `db` service.
FROM postgres:17-alpine

COPY backup.sh /usr/local/bin/backup.sh
RUN chmod 0755 /usr/local/bin/backup.sh

ENTRYPOINT ["/usr/local/bin/backup.sh"]
