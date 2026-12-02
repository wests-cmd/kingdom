# Local model resource admission

Kingdom checks a fresh host memory and swap snapshot immediately before sending a local model request. On Linux, the snapshot is capped by a visible finite cgroup v2 memory limit and usage, or the conventional v1 memory controller when v2 is absent or unlimited. A finite limit with missing or malformed usage fails closed. If no finite visible limit exists, the host snapshot remains the fallback.

This is a gross-pressure guard, not proof that a particular model, quantization, context window, KV cache, GPU allocation or runtime will fit. It does not attest nested cgroup limits or a model server in a separate container. The controller's memory is never used to admit a non-loopback remote model. A local pressure rejection does not silently route to a remote provider or trigger a model download; the owner must free memory or explicitly choose another already-configured connection.

The measurements are read on each request and are not cached. They still cannot guarantee that memory will remain available after admission. Real small, medium and large model measurements and physical multi-computer tests remain separate acceptance requirements.
