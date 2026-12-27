FROM postgres:17-alpine
RUN apk add --no-cache age rclone \
  && mkdir -p /backups /state && chown postgres:postgres /backups /state
COPY --chmod=755 backup.sh /usr/local/bin/backup
COPY --chmod=755 restore.sh /usr/local/bin/restore
USER postgres
ENTRYPOINT []
CMD ["backup", "--forever"]
