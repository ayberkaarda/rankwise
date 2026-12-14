FROM pgvector/pgvector:pg16@sha256:e6d8e5e37ceb25639628e11ca011b90ff6f2b7beb9c2698b2575f3b0038a4c30
COPY prepare-roles.sh /usr/local/bin/prepare-roles
COPY database-url.sh /usr/local/bin/database-url
COPY access-token.sh /usr/local/bin/access-token
COPY new-secret.sh /usr/local/bin/new-secret
# One folder per secret, so that a container can be given the password of its own role only. A volume
# that is mounted there for the first time takes the owner over. The group is that of the user in the
# API image, which may read and not write.
RUN groupadd --gid 10001 rankwise \
    && chmod 0755 /usr/local/bin/prepare-roles /usr/local/bin/database-url \
        /usr/local/bin/access-token /usr/local/bin/new-secret \
    && install --directory --owner=postgres --group=rankwise --mode=2750 \
        /run/rankwise/owner /run/rankwise/api /run/rankwise/worker /run/rankwise/access
USER postgres
