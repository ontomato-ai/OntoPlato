# Additive extension jar for the data engine.
#
# The runtime image ships a JRE only, so the class is generated outside this
# image with JDK 17 (see FusionGenerate.java and README.md), then packaged here.
# The engine's classpath already covers /app/lib/* and its component scan covers
# io.ontomato.dataengine, so adding the jar is the whole change.
ARG DATA_ENGINE_IMAGE
FROM ${DATA_ENGINE_IMAGE}

COPY fusion-extension.jar /app/lib/fusion-extension.jar