FROM java-recipe
COPY enterprise/ /src/enterprise/

ARG REACTOR_DIR
ARG APP_MODULE
ARG APP_LIB_MODULES
ARG EXCLUDE_ARTIFACT_IDS
ARG MVNW_REPOURL
RUN --mount=type=secret,id=maven-settings,required=true \
    --mount=type=cache,target=/root/.m2 \
    MAVEN_SETTINGS=/run/secrets/maven-settings /usr/local/bin/export-java.sh
