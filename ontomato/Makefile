NODE ?= node
HOST_ARCH := $(shell $(NODE) -p "process.arch === 'x64' ? 'amd64' : process.arch")
ARCH ?= $(HOST_ARCH)

.PHONY: agent-runtime gateway

agent-runtime:
	$(NODE) apps/agent-runtime/build.mjs --arch $(ARCH)

gateway:
	$(NODE) apps/gateway/build.mjs --arch $(ARCH)
