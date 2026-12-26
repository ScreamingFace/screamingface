# Changelog

## [2.1.0](https://github.com/ScreamingFace/screamingface/compare/url4-v2.0.0...url4-v2.1.0) (2026-12-26)


### Features

* **engine,sdk,url4:** query a SyftHub source from a url4 expression and from sf recipes (OME-2135) ([#2375](https://github.com/ScreamingFace/screamingface/issues/2375)) ([6975044](https://github.com/ScreamingFace/screamingface/commit/6975044b27a3f3139308f1856b96e69310dbd76b))
* **url4:** expose authored carrier sites ([#2154](https://github.com/ScreamingFace/screamingface/issues/2154)) ([376f7e1](https://github.com/ScreamingFace/screamingface/commit/376f7e156040961487a79dc5aba60a514246514d))
* **url4:** inspect executable carriers ([#2131](https://github.com/ScreamingFace/screamingface/issues/2131)) ([b30bf30](https://github.com/ScreamingFace/screamingface/commit/b30bf3056832124108810958659439444c09cbee))


### Performance

* **url4:** eliminate quadratic unterminated-quote rescanning ([#2435](https://github.com/ScreamingFace/screamingface/issues/2435)) ([01201f5](https://github.com/ScreamingFace/screamingface/commit/01201f50db6cbedee586a4024aa69f698b94faa7))

## [2.0.0](https://github.com/ScreamingFace/screamingface/compare/url4-v1.5.1...url4-v2.0.0) (2026-11-27)


### ⚠ BREAKING CHANGES

* **engine:** one executor for every engine request; remove the node tier ([#1085](https://github.com/ScreamingFace/screamingface/issues/1085))
* **url4:** code-pointer intents and named jobs run as RDS calls; see [Migrating to 2.0](https://github.com/ScreamingFace/screamingface/blob/url4-v2.0.0/packages/url4/README.md#migrating-to-20) ([#1342](https://github.com/ScreamingFace/screamingface/issues/1342)) ([06d7e05](https://github.com/ScreamingFace/screamingface/commit/06d7e055dad0c814afe3db4876db40d0084e92c5))

### Features

* **client:** support fusion quorum and per-member optional policy ([#1340](https://github.com/ScreamingFace/screamingface/issues/1340)) ([5e1d30c](https://github.com/ScreamingFace/screamingface/commit/5e1d30ccbc12e0645c6682777d27f129615c60ac))
* **engine:** admit runs on queue depth and fair-schedule them per caller ([#821](https://github.com/ScreamingFace/screamingface/issues/821)) ([5263388](https://github.com/ScreamingFace/screamingface/commit/526338880a7eee573685134ba123c34d788b82e2))
* **engine:** build image and file content parts from the run's url4 attachments ([#1588](https://github.com/ScreamingFace/screamingface/issues/1588)) ([97ec418](https://github.com/ScreamingFace/screamingface/commit/97ec4183ce550882ee93fc00308a6b2986b696b0))
* **engine:** forward image and file input tokens into the run cost ([#1572](https://github.com/ScreamingFace/screamingface/issues/1572)) ([8de39b8](https://github.com/ScreamingFace/screamingface/commit/8de39b882e2631574e294f2639730474bd76c456))
* **screamingface-engine:** run configured endpoint chat routes privately with one world config ([#1606](https://github.com/ScreamingFace/screamingface/issues/1606)) ([143d4bc](https://github.com/ScreamingFace/screamingface/commit/143d4bcf8ea973fa30b6bda73fc270439f7bb168))
* standard metadata (cost, latency, tokens) on every cached response ([#930](https://github.com/ScreamingFace/screamingface/issues/930)) ([0d2c00f](https://github.com/ScreamingFace/screamingface/commit/0d2c00f829287b3d8fa1adc8dd380ff3e10b6b06))
* **url4:** add safe node-scoped structured Log emission ([#877](https://github.com/ScreamingFace/screamingface/issues/877)) ([cfd3eb3](https://github.com/ScreamingFace/screamingface/commit/cfd3eb38de92c7dc9efc3222a5cbd34937a6f988))
* **url4:** carry a frozen attachments manifest through runs, fan-out, reduce and iteration ([#1587](https://github.com/ScreamingFace/screamingface/issues/1587)) ([2cd0cbf](https://github.com/ScreamingFace/screamingface/commit/2cd0cbf8df3e0406cf92ef50d501ae27a08d984a))
* **url4:** expose a native iteration index ([#1039](https://github.com/ScreamingFace/screamingface/issues/1039)) ([375b680](https://github.com/ScreamingFace/screamingface/commit/375b6803499a6f5d7473f4caeed82684fcbc0715))
* **url4:** fetch sources as bytes with their media type ([#1478](https://github.com/ScreamingFace/screamingface/issues/1478)) ([247eb4b](https://github.com/ScreamingFace/screamingface/commit/247eb4bc6f3749bc83863de3dea5bf942379fa91))
* **url4:** guard source fetches by destination (SSRF), https sources and url4:// peers ([#1521](https://github.com/ScreamingFace/screamingface/issues/1521)) ([506c091](https://github.com/ScreamingFace/screamingface/commit/506c09178da3e222f3615ddf65d16cb6b56cdbe6))
* **url4:** hand an in-process endpoint its call without the wire round trip ([#1687](https://github.com/ScreamingFace/screamingface/issues/1687)) ([d21db91](https://github.com/ScreamingFace/screamingface/commit/d21db91968ee2d571f072d61c011ccf15df948ab))
* **url4:** let a named expand source take at most one element ([#1995](https://github.com/ScreamingFace/screamingface/issues/1995)) ([d2431eb](https://github.com/ScreamingFace/screamingface/commit/d2431eb830f7c2ce796dc1370ca3881521512379))
* **url4:** resolve blob file refs at the evaluating node ([#1482](https://github.com/ScreamingFace/screamingface/issues/1482)) ([15bea12](https://github.com/ScreamingFace/screamingface/commit/15bea12007526663e327d3b6b23b760c884a4f57))
* **url4:** tell a guarded subtree which retry it runs and why ([571c58a](https://github.com/ScreamingFace/screamingface/commit/571c58a0523b2048460a940593f1f29a894123ca))


### Bug Fixes

* **engine:** refuse url4:// remote-node calls in engine runs ([#1750](https://github.com/ScreamingFace/screamingface/issues/1750)) ([455166b](https://github.com/ScreamingFace/screamingface/commit/455166b0dfe4475534503d82158d18622a086dfd))
* **repo:** bump every live lock file's security alerts and drop the legacy desktop build output ([2281faf](https://github.com/ScreamingFace/screamingface/commit/2281faf7d08f5027aed977edd9112c25c34e5d77))
* **url4, screamingface-engine:** give a hand-built judge retry a fresh reply instead of the cached garbled one (OME-1533) ([8acf81a](https://github.com/ScreamingFace/screamingface/commit/8acf81a023974ff42dc42c0d00d237e9bc7fca2b))
* **url4:** correct the JobRunner capacity contract ([#815](https://github.com/ScreamingFace/screamingface/issues/815)) ([ead1c84](https://github.com/ScreamingFace/screamingface/commit/ead1c849397930b9345504435411d5366ca07e93))
* **url4:** refuse source URLs with embedded credentials ([#1605](https://github.com/ScreamingFace/screamingface/issues/1605)) ([a7e5d85](https://github.com/ScreamingFace/screamingface/commit/a7e5d85770d775ab05c5fef4b43d61bd2d5a2d1d))
* **url4:** source guard follow-ups: DNS fallback, bounded pools, deadline through decoding ([#1555](https://github.com/ScreamingFace/screamingface/issues/1555)) ([ca7738b](https://github.com/ScreamingFace/screamingface/commit/ca7738b160eca80e65b8e5e701cd3dc9cda03e46))


### Performance

* **url4:** parse large collections once and release finished node results ([#1622](https://github.com/ScreamingFace/screamingface/issues/1622)) ([06c4464](https://github.com/ScreamingFace/screamingface/commit/06c4464154449540ae2d45f07bedd88080ab54a6))


### Refactors

* **engine:** one executor for every engine request; remove the node tier ([#1085](https://github.com/ScreamingFace/screamingface/issues/1085)) ([d64d5e9](https://github.com/ScreamingFace/screamingface/commit/d64d5e942b37fab45ce14f95a015ee9a2e44a775))
* **engine:** remove retired profile carrier ([#1231](https://github.com/ScreamingFace/screamingface/issues/1231)) ([641601f](https://github.com/ScreamingFace/screamingface/commit/641601f37a7c40ea6cf96abda187a565a2108df8))

## [1.5.1](https://github.com/ScreamingFace/screamingface/compare/url4-v1.5.0...url4-v1.5.1) (2026-08-27)


### Bug Fixes

* **screamingface-engine:** preserve upstream grading errors instead of masking them (OME-924) ([3e12e21](https://github.com/ScreamingFace/screamingface/commit/3e12e2186aedfe9f2784d1a5acf74c4c9b6e5791))
* **screamingface-engine:** reconcile OME-993 with OME-924's fail-fast grading ([6786aef](https://github.com/ScreamingFace/screamingface/commit/6786aefdff4c0161d7604e2d59b71fedd7c069fa))
* **screamingface-engine:** surface the real judge failure instead of an envelope error ([b53ccfe](https://github.com/ScreamingFace/screamingface/commit/b53ccfedff1465dd8c8e7abbd9febd345eee7ea1))
* **url4:** preserve code and retryable in collected error payloads ([e102c9a](https://github.com/ScreamingFace/screamingface/commit/e102c9a0ff12430383b1cd15840178aec99829d1))
* **url4:** preserve remote span authority ([8c7c8bf](https://github.com/ScreamingFace/screamingface/commit/8c7c8bf9e4aeb1b99fbf90235762c8042348cf34))
* **url4:** report relative routes in span names ([3e3da86](https://github.com/ScreamingFace/screamingface/commit/3e3da86ee6605cbd0da93736f14bbe9c3e7b1377))
* **url4:** report relative routes in span names ([34cea42](https://github.com/ScreamingFace/screamingface/commit/34cea424b4fc1f5bd7735a30f8311c6b8abc9ecc))


### Refactors

* **url4:** keep route span detail minimal ([e0c7ac5](https://github.com/ScreamingFace/screamingface/commit/e0c7ac504d7a25f2dce75ac8bcc431e3ce806f83))

## [1.5.0](https://github.com/ScreamingFace/screamingface/compare/url4-v1.4.1...url4-v1.5.0) (2026-08-19)


### Features

* deliver large Evaluation results in full instead of cutting them off at 1 MiB ([0712043](https://github.com/ScreamingFace/screamingface/commit/07120439865973cff99c5c280fc990bf9b5cb0d0))
* report real run cost from provider-authored OpenRouter evidence ([05d85f1](https://github.com/ScreamingFace/screamingface/commit/05d85f1fb136b24c8d8b43f4bf656e6c93a93f20))
* **screamingface-engine:** rename apps/url4-cloud to apps/screamingface-engine ([3246d96](https://github.com/ScreamingFace/screamingface/commit/3246d96d05673e0707cf938cae65de2e696154c8))
* **url4:** allow a total-only cost and widen the usage seam ([f51d3d3](https://github.com/ScreamingFace/screamingface/commit/f51d3d37d6d82717687d2be5829fcb0c4739d35c))
* **url4:** result frames carry an inline body or an artifact claim ticket ([63cbf96](https://github.com/ScreamingFace/screamingface/commit/63cbf96f7a65872aa38fe73aed8fa51c1874cc74))


### Documentation

* **screamingface-engine:** update agent config, diagrams and stale paths ([1d2c047](https://github.com/ScreamingFace/screamingface/commit/1d2c047b2c522dee3df2dc9ea920d36f05584eea))

## [1.4.1](https://github.com/ScreamingFace/screamingface/compare/url4-v1.4.0...url4-v1.4.1) (2026-08-12)


### Documentation

* additively refresh repo READMEs — product framing + doc links ([c41c3b5](https://github.com/ScreamingFace/screamingface/commit/c41c3b5813014020b424aab10bd94648a807f361))
* additively refresh repo READMEs — product framing + doc links ([bed4b12](https://github.com/ScreamingFace/screamingface/commit/bed4b121a4c0569bb31923a258feb0dcbefa3325))

## [1.4.0](https://github.com/ScreamingFace/screamingface/compare/url4-v1.3.0...url4-v1.4.0) (2026-08-10)


### Features

* **url4:** per-run cache policy for the aigateway global response cache ([#518](https://github.com/ScreamingFace/screamingface/issues/518)) ([245e0a4](https://github.com/ScreamingFace/screamingface/commit/245e0a478d0c4d7635a90cf06a50b5b2ddf37d93))

## [1.3.0](https://github.com/ScreamingFace/screamingface/compare/url4-v1.2.0...url4-v1.3.0) (2026-08-06)


### Features

* **url4:** add benchmark runtime foundations ([1d6ca0c](https://github.com/ScreamingFace/screamingface/commit/1d6ca0c75c6684e37834035231d849d73c7fef82))
* **url4:** let a command route take the intent on stdin ([1eef717](https://github.com/ScreamingFace/screamingface/commit/1eef7179605baa7e208a88b62f9bab094fa00788))


### Bug Fixes

* **url4:** report the model that actually served a call ([7980f36](https://github.com/ScreamingFace/screamingface/commit/7980f364af969fd257c731ad1cf28386e1fdfe78))
* **url4:** the AST path wires outer bindings into an iteration body too ([a4a5a2c](https://github.com/ScreamingFace/screamingface/commit/a4a5a2c61e6bc730b2a30f05485c04793d24382d))
* **url4:** wire outer scope bindings into iteration bodies ([84f9d38](https://github.com/ScreamingFace/screamingface/commit/84f9d38ebf13ae3791e7871fb0447c48bc81f989))


### Refactors

* **url4:** the AST reference walk reads the reserved row names too ([238c51c](https://github.com/ScreamingFace/screamingface/commit/238c51c879fba569c59bd52bd10e9e2de2e55419))

## [1.2.0](https://github.com/ScreamingFace/screamingface/compare/url4-v1.1.0...url4-v1.2.0) (2026-08-05)


### Features

* **url4-cloud:** capture finish_reason and refusal, classify a refused turn ([#506](https://github.com/ScreamingFace/screamingface/issues/506)) ([b594d6f](https://github.com/ScreamingFace/screamingface/commit/b594d6fcc11b10c4593d1fbe4d95ab3c7adc4bc1))
* **url4:** add a ModelResponse observation event and its ctx-less sink ([#488](https://github.com/ScreamingFace/screamingface/issues/488)) ([b787cf5](https://github.com/ScreamingFace/screamingface/commit/b787cf5d63ab364928229723adfc7655d220a779))

## [1.1.0](https://github.com/ScreamingFace/screamingface/compare/url4-v1.0.0...url4-v1.1.0) (2026-07-31)


### Features

* **url4-cloud:** url4 engine integration — backend/runner/shared split, observer seam, local mode ([#425](https://github.com/ScreamingFace/screamingface/issues/425)) ([ac888c5](https://github.com/ScreamingFace/screamingface/commit/ac888c5c5a56fb92b36760675c0cce8fcafc144c))

## [1.0.0](https://github.com/ScreamingFace/screamingface/compare/url4-v0.1.0...url4-v1.0.0) (2026-07-27)


### ⚠ BREAKING CHANGES

* **url4:** url4 serve/eval CLI — commands, read registries, path-qualified @ (OME-466) ([#402](https://github.com/ScreamingFace/screamingface/issues/402))

### Features

* **url4:** url4 serve/eval CLI — commands, read registries, path-qualified @ (OME-466) ([#402](https://github.com/ScreamingFace/screamingface/issues/402)) ([5d8a701](https://github.com/ScreamingFace/screamingface/commit/5d8a701a77b22b4e975138a7299b505d3225df19))

## 0.1.0 (2026-07-15)


### Features

* **url4:** package v1 SDK ([#389](https://github.com/ScreamingFace/screamingface/issues/389)) ([56f932b](https://github.com/ScreamingFace/screamingface/commit/56f932b61dd0e3bee8532c68914d4fbb07947b5d))
