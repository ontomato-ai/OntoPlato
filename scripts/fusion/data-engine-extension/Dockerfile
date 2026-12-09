# Additive extension jar for the data engine.
#
# The runtime image ships a JRE only, so the class is compiled outside this
# image with a JDK 17 container against the engine's own jars (bytecode 17 runs
# on the 21 runtime): first /app/lib, then /opt/datarag/lib for Spring Web.
# The engine's classpath already covers /app/lib/* and its component scan covers
# io.ontomato.dataengine, so adding the jar is the whole change.
#
# Compile (adjust DATA_ENGINE for the running image):
#   docker cp <engine>:/app/lib libs
#   docker cp <engine>:/opt/datarag/lib runtime-libs
#   docker run --rm -v $PWD/libs:/libs:ro -v $PWD/runtime-libs:/runtime-libs:ro \
#     -v $PWD:/src dk.uino.cn/west/business/azuljdk:17.0.17 \
#     sh -c 'javac -source 17 -target 17 -cp "/libs/*:/runtime-libs/*" -d /classes /src/FusionPingController.java \
#            && cd /classes && jar --create --file /src/fusion-extension.jar .'
#
# Build:
#   docker build --network none --build-arg DATA_ENGINE_IMAGE=<engine image> -t datagov-fusion/data-engine:<tag> .
ARG DATA_ENGINE_IMAGE
FROM ${DATA_ENGINE_IMAGE}

COPY fusion-extension.jar /app/lib/fusion-extension.jar
