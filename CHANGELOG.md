# Changelog

## [1.0.0-alpha.54](https://github.com/thesadaproject/sada/compare/sada-v1.0.0-alpha.53...sada-v1.0.0-alpha.54) (2026-12-23)


### Bug Fixes

* **prayer:** return user-friendly errors when Mawaqit lookup fails ([#254](https://github.com/thesadaproject/sada/issues/254)) ([d6a9ad9](https://github.com/thesadaproject/sada/commit/d6a9ad9596451cd78425358c7b8cf56b9c911f11))
* **screen:** show waiting state in captions panel before first sentence ([#256](https://github.com/thesadaproject/sada/issues/256)) ([768ad9f](https://github.com/thesadaproject/sada/commit/768ad9ff54fb429d3fe7be98405ba81c6e595d54))
* **settings:** reject out-of-range clip count with 422 instead of clamping ([#255](https://github.com/thesadaproject/sada/issues/255)) ([f0dbfc8](https://github.com/thesadaproject/sada/commit/f0dbfc87dc8f3dad8cc2754fb25027a6c1560f1b))

## [1.0.0-alpha.53](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.53...sada-v1.0.0-alpha.53) (2026-12-23)


### ⚠ BREAKING CHANGES

* **live:** a source without the Studio (OBS, a camera read by the server) is relayed as it arrives: no screen, banner or mute, the prayer included.

### Features

* **live:** start the khutba when the imam is at the minbar and begins to speak ([#244](https://github.com/thesadaproject/sada/issues/244)) ([044b044](https://github.com/thesadaproject/sada/commit/044b044784076865f8db37e48ce974ba547d1425))
* **live:** the orchestrator relays the stream and no longer composes it ([#252](https://github.com/thesadaproject/sada/issues/252)) ([3220c43](https://github.com/thesadaproject/sada/commit/3220c433aa1ec226b7e0ec31795e7bbba434c56f))
* **screens:** French subtitles of the khutba, live on the mosque's screens ([#247](https://github.com/thesadaproject/sada/issues/247)) ([38d2b70](https://github.com/thesadaproject/sada/commit/38d2b70a47017d87712a1e8265f76a6a3e5b2b6e))
* show the Studio's picture on the mosque screens directly over the local network ([#250](https://github.com/thesadaproject/sada/issues/250)) ([4a08a1d](https://github.com/thesadaproject/sada/commit/4a08a1d369d71c11113c815490ec0f4599f2379f))


### Bug Fixes

* **clips:** the vertical crop follows the imam ([#248](https://github.com/thesadaproject/sada/issues/248)) ([5f5cc08](https://github.com/thesadaproject/sada/commit/5f5cc08c367d1e8aa1d1ae4de3e8259cceb46f18))
* never name a verse from a set phrase of the khutba ([#249](https://github.com/thesadaproject/sada/issues/249)) ([6e811b6](https://github.com/thesadaproject/sada/commit/6e811b6e6defccb7fa8fdefb4aee99b0cbf14dec))
* **screens:** leave WebRTC when a TV box decodes no picture ([#245](https://github.com/thesadaproject/sada/issues/245)) ([2e45c63](https://github.com/thesadaproject/sada/commit/2e45c63706fcbd31a9b35e962549f8c129c217d9))

## [0.1.0-alpha.53](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.52...sada-v0.1.0-alpha.53) (2026-12-22)


### Features

* **contract:** publish the values Sada Studio reproduces, refuse a slug the receivers cannot read ([#225](https://github.com/thesadaproject/sada/issues/225)) ([93a771c](https://github.com/thesadaproject/sada/commit/93a771c73eabca5db87cbe5eec79e72b4229bd0f))


### Bug Fixes

* **deps:** require Python 3.11 ([#239](https://github.com/thesadaproject/sada/issues/239)) ([91ec1a6](https://github.com/thesadaproject/sada/commit/91ec1a6fe7886540cdb38f86795d199f2d8921ca))
* **monitoring:** quote YAML strings in Grafana alerting provisioning templates ([#212](https://github.com/thesadaproject/sada/issues/212)) ([5328b42](https://github.com/thesadaproject/sada/commit/5328b42bcd642c0f891790504a1f35c96a77340f))
* **screens:** compute the template variables in one place, close the rendering browser ([#219](https://github.com/thesadaproject/sada/issues/219)) ([f0a139f](https://github.com/thesadaproject/sada/commit/f0a139fd13fcf328aa7abbd0c903340b2538f7f0))

## [0.1.0-alpha.52](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.51...sada-v0.1.0-alpha.52) (2026-12-12)


### Features

* **backoffice:** wake orchestrators around the agenda ([#203](https://github.com/thesadaproject/sada/issues/203)) ([837ce70](https://github.com/thesadaproject/sada/commit/837ce70cb425d46109b0f9da8ca6b787b915ed21))
* **live:** draw the recited verse in the engine ([#204](https://github.com/thesadaproject/sada/issues/204)) ([ac52d8d](https://github.com/thesadaproject/sada/commit/ac52d8dc88d326b319881b53f35ccb2d7b73cc94))
* **pipeline:** process remotely by default, with an optional GPU executor ([#201](https://github.com/thesadaproject/sada/issues/201)) ([9cd573f](https://github.com/thesadaproject/sada/commit/9cd573febe6ff69dcdd825e1376e2d7c63ab50f2))

## [0.1.0-alpha.51](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.50...sada-v0.1.0-alpha.51) (2026-12-11)


### Features

* follow Quran recitation live and in post-live processing ([#196](https://github.com/thesadaproject/sada/issues/196)) ([25a395c](https://github.com/thesadaproject/sada/commit/25a395c8ea67637c1370da295ca4f8cf6c63ff3d))


### Bug Fixes

* 24 race/state bugs found with Tear models ([#189](https://github.com/thesadaproject/sada/issues/189)) ([1503e6e](https://github.com/thesadaproject/sada/commit/1503e6eb25a63e123eac1536c3261af91a675aaf))

## [0.1.0-alpha.50](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.49...sada-v0.1.0-alpha.50) (2026-12-09)


### Bug Fixes

* **backoffice:** BEFORE preview shows the class about to start ([#187](https://github.com/thesadaproject/sada/issues/187)) ([4deae2f](https://github.com/thesadaproject/sada/commit/4deae2f80aebe3bae6104533f3b9386d72653a60))

## [0.1.0-alpha.49](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.48...sada-v0.1.0-alpha.49) (2026-12-09)


### Features

* **screen:** Sada Screen receivers for the mosque's TVs ([#185](https://github.com/thesadaproject/sada/issues/185)) ([ca9f1c5](https://github.com/thesadaproject/sada/commit/ca9f1c5eb8e8a08ce9e543a6a024b2c761cc46e9))

## [0.1.0-alpha.48](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.47...sada-v0.1.0-alpha.48) (2026-12-07)


### Bug Fixes

* **ci:** approve the held CI run of the release PR ([#183](https://github.com/thesadaproject/sada/issues/183)) ([22a8251](https://github.com/thesadaproject/sada/commit/22a82513b124407a116261b4156ba355adfca400))
* **ci:** drop the manual CI dispatch on release PRs ([#181](https://github.com/thesadaproject/sada/issues/181)) ([5e09e63](https://github.com/thesadaproject/sada/commit/5e09e63c1f6d5f8ca50c67e1711cb61dcf705752))

## [0.1.0-alpha.47](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.46...sada-v0.1.0-alpha.47) (2026-12-07)


### Bug Fixes

* **web:** remove UI smells ([#179](https://github.com/thesadaproject/sada/issues/179)) ([8137939](https://github.com/thesadaproject/sada/commit/813793926bfa30b81cca4baeb317ccdf66450a66))

## [0.1.0-alpha.46](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.45...sada-v0.1.0-alpha.46) (2026-12-07)


### Bug Fixes

* **clips:** plusieurs fins candidates par extrait, le modèle choisit la fin du point ([#176](https://github.com/thesadaproject/sada/issues/176)) ([9e577f3](https://github.com/thesadaproject/sada/commit/9e577f3ac81b2cfc9b6e87a621361fd53d8c43ef))
* **import:** un dossier de sortie par mosquée, plus d'écrasement entre mosquées ([#177](https://github.com/thesadaproject/sada/issues/177)) ([c395c70](https://github.com/thesadaproject/sada/commit/c395c70287b636739d938edd8a330771b73cc70e))

## [0.1.0-alpha.45](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.44...sada-v0.1.0-alpha.45) (2026-12-06)


### Features

* **pipeline:** transcribe French/Arabic courses with a context prompt, short chunks and script guards ([#174](https://github.com/thesadaproject/sada/issues/174)) ([75f397b](https://github.com/thesadaproject/sada/commit/75f397b65c0e98d9e23a2cd5ff2dbe0b81d46666))

## [0.1.0-alpha.44](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.43...sada-v0.1.0-alpha.44) (2026-12-06)


### Bug Fixes

* show the real post-live processing step ([460230b](https://github.com/thesadaproject/sada/commit/460230b914e2c11de3fab4f4bae3712c64d72ce0))

## [0.1.0-alpha.43](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.42...sada-v0.1.0-alpha.43) (2026-12-06)


### Features

* **programme:** number the sessions of a recurring entry from its first one ([9643fd7](https://github.com/thesadaproject/sada/commit/9643fd7f6e14e5569573fb69c08a8e99a5d12ba8))

## [0.1.0-alpha.42](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.41...sada-v0.1.0-alpha.42) (2026-12-06)


### Bug Fixes

* **planning:** count the missing replays marked from the returned rows, not rowcount ([#167](https://github.com/thesadaproject/sada/issues/167)) ([5c1c96f](https://github.com/thesadaproject/sada/commit/5c1c96f71282efb6ecd7a05fe8d0cd155bb6dcf2))

## [0.1.0-alpha.41](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.40...sada-v0.1.0-alpha.41) (2026-12-06)


### Features

* **planning:** replay manquant, import depuis le planning, séance non tenue ([#165](https://github.com/thesadaproject/sada/issues/165)) ([0ba5abe](https://github.com/thesadaproject/sada/commit/0ba5abee3e21299952cd44856175f9aaf24321e2))

## [0.1.0-alpha.40](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.39...sada-v0.1.0-alpha.40) (2026-12-05)


### Bug Fixes

* **clips:** retry ffmpeg download on transient errors ([#163](https://github.com/thesadaproject/sada/issues/163)) ([a57bc1e](https://github.com/thesadaproject/sada/commit/a57bc1e32e842820e82f301747a4945c46602197))

## [0.1.0-alpha.39](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.38...sada-v0.1.0-alpha.39) (2026-11-30)


### Features

* **clips:** connexion et téléversement vers une instance Sada ([#152](https://github.com/thesadaproject/sada/issues/152)) ([744d483](https://github.com/thesadaproject/sada/commit/744d483a274f1a99f1ff36e0ce87993bf1f8c9ef))
* **clips:** rapatrier Sada Clips & Habillage dans le monorepo ([2ba9e44](https://github.com/thesadaproject/sada/commit/2ba9e44d881c9c301c03a68a8ae0785cb27dbd46))

## [0.1.0-alpha.38](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.37...sada-v0.1.0-alpha.38) (2026-11-29)


### Features

* **web:** liens légaux et information cookies à la connexion ([4710a5d](https://github.com/thesadaproject/sada/commit/4710a5d32b40c329e7c13c662bea42a57c9ce45c))

## [0.1.0-alpha.37](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.36...sada-v0.1.0-alpha.37) (2026-11-28)


### Bug Fixes

* **live:** the "avant" screen announces the planned session, not always the khutba ([#146](https://github.com/thesadaproject/sada/issues/146)) ([32261a6](https://github.com/thesadaproject/sada/commit/32261a679bf0857183d3fa58f03117795a10429f))

## [0.1.0-alpha.36](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.35...sada-v0.1.0-alpha.36) (2026-11-28)


### Features

* **live:** a live started by hand stays manual, fajr guard, tarawih night on air from isha ([#144](https://github.com/thesadaproject/sada/issues/144)) ([43c63af](https://github.com/thesadaproject/sada/commit/43c63afe9a34c946ba609a9d8e14361a1b4f5c56))

## [0.1.0-alpha.35](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.34...sada-v0.1.0-alpha.35) (2026-11-28)


### Bug Fixes

* **regie:** a scene picked off air reaches the studio's preview ([#142](https://github.com/thesadaproject/sada/issues/142)) ([4e6088a](https://github.com/thesadaproject/sada/commit/4e6088a7ba3bc58584ccf717487803ca7abf213e))

## [0.1.0-alpha.34](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.33...sada-v0.1.0-alpha.34) (2026-11-28)


### Bug Fixes

* **encoder:** the studio passthrough never stays stuck on a server slate ([#140](https://github.com/thesadaproject/sada/issues/140)) ([8086ab9](https://github.com/thesadaproject/sada/commit/8086ab95654fba55d6e3ba656db1d11a28b9d745))

## [0.1.0-alpha.33](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.32...sada-v0.1.0-alpha.33) (2026-11-28)


### Features

* **tarawih:** Ramadan-ready nights: qiyam at a fixed hour, no time limit, disk and reconnection safeguards ([#138](https://github.com/thesadaproject/sada/issues/138)) ([81a8d4e](https://github.com/thesadaproject/sada/commit/81a8d4e0740fd32e059edc148850dea98abb5129))

## [0.1.0-alpha.32](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.31...sada-v0.1.0-alpha.32) (2026-11-27)


### Bug Fixes

* **tarawih:** every night of the month is kept and imported whole ([#136](https://github.com/thesadaproject/sada/issues/136)) ([765760b](https://github.com/thesadaproject/sada/commit/765760bd7fe402bb81fb77ccb99a02a06fdf945c))

## [0.1.0-alpha.31](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.30...sada-v0.1.0-alpha.31) (2026-11-27)


### Features

* **live:** keep the live open on a reconnection screen when the studio's signal is lost ([#134](https://github.com/thesadaproject/sada/issues/134)) ([7a72e2e](https://github.com/thesadaproject/sada/commit/7a72e2eb018da7b30e4add8401c14a13e3312197))

## [0.1.0-alpha.30](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.29...sada-v0.1.0-alpha.30) (2026-11-27)


### Bug Fixes

* **encoder:** probe the relay named in the input URL; preprod build refreshes front ends ([#131](https://github.com/thesadaproject/sada/issues/131)) ([6c25934](https://github.com/thesadaproject/sada/commit/6c259348bd46329175f7bbe91ed9a4c8705d5d0d))
* four low defects seen in preprod (encoder start-up wait, stale message, end screen restart, settings gear) ([#130](https://github.com/thesadaproject/sada/issues/130)) ([6aaa63b](https://github.com/thesadaproject/sada/commit/6aaa63be40c6fe53bcf5f81414c5b13208291ebc))
* **orchestrator:** a scene taken off air only changes the picture, never starts a live ([#129](https://github.com/thesadaproject/sada/issues/129)) ([3a0e958](https://github.com/thesadaproject/sada/commit/3a0e958822c3b8125baad47e744aeeb7a7e3f238))
* **preprod:** orchestrator healthcheck probes its own API port ([#133](https://github.com/thesadaproject/sada/issues/133)) ([66a64cb](https://github.com/thesadaproject/sada/commit/66a64cb2c5d8a5c401095c3799dddc146f505cba))
* **studio-link:** a stale live announcement must not reopen a session after a stop ([#132](https://github.com/thesadaproject/sada/issues/132)) ([e9d670f](https://github.com/thesadaproject/sada/commit/e9d670fb16a125ea6e1d257895c271557f52b078))
* **studio:** scene never starts a live, precise preview codes, targeted preview writes ([#127](https://github.com/thesadaproject/sada/issues/127)) ([5ecd1b9](https://github.com/thesadaproject/sada/commit/5ecd1b95ed7d29271152b20f0fa928dde061220c))

## [0.1.0-alpha.29](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.28...sada-v0.1.0-alpha.29) (2026-11-27)


### Features

* **settings:** the video input is the Sada Studio, and an old OBS key can be revoked ([#125](https://github.com/thesadaproject/sada/issues/125)) ([3c0edac](https://github.com/thesadaproject/sada/commit/3c0edac5671e68551795438a0d5b2ad68df28562))

## [0.1.0-alpha.28](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.27...sada-v0.1.0-alpha.28) (2026-11-27)


### Features

* **onboarding:** the picture comes from the Sada Studio, installed and linked from the first screen ([#123](https://github.com/thesadaproject/sada/issues/123)) ([0456eb4](https://github.com/thesadaproject/sada/commit/0456eb41a4c664cb9005a7447e341b0be8f24dc1))

## [0.1.0-alpha.27](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.26...sada-v0.1.0-alpha.27) (2026-11-27)


### Bug Fixes

* **regie:** starting the live from the control room puts the Sada Studio on air ([#121](https://github.com/thesadaproject/sada/issues/121)) ([6fa5247](https://github.com/thesadaproject/sada/commit/6fa5247b89b3dbf75905ae71eca15143491f8b73))

## [0.1.0-alpha.26](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.25...sada-v0.1.0-alpha.26) (2026-11-27)


### Features

* **regie:** the web control room drives the Sada Studio, with its picture on demand ([#119](https://github.com/thesadaproject/sada/issues/119)) ([0535e3e](https://github.com/thesadaproject/sada/commit/0535e3eb0299bc659c4462483fed1628fdffc9f7))

## [0.1.0-alpha.25](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.24...sada-v0.1.0-alpha.25) (2026-11-27)


### Bug Fixes

* **live:** a scene picked by hand stays on air, and a Studio reconnection never brings back the server's picture ([#117](https://github.com/thesadaproject/sada/issues/117)) ([c2b322d](https://github.com/thesadaproject/sada/commit/c2b322dbabace1c13d052a2396adc11036565ef6))

## [0.1.0-alpha.24](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.23...sada-v0.1.0-alpha.24) (2026-11-26)


### Bug Fixes

* **web:** the Régie clock shows 00:49:38 after midnight, not 49:38 ([#115](https://github.com/thesadaproject/sada/issues/115)) ([e607d54](https://github.com/thesadaproject/sada/commit/e607d5420c6384e9b3a93db89d5a04bd9f40f834))

## [0.1.0-alpha.23](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.22...sada-v0.1.0-alpha.23) (2026-11-26)


### Features

* **stream:** 720p at 30 images per second at least, 60 opt-in ([#110](https://github.com/thesadaproject/sada/issues/110)) ([a4d1e08](https://github.com/thesadaproject/sada/commit/a4d1e08acb9bead482cf20d4a85881d85b836ef5))
* **web:** a dashboard built around today: live state, countdown, the day's programme ([#114](https://github.com/thesadaproject/sada/issues/114)) ([7c9fc0c](https://github.com/thesadaproject/sada/commit/7c9fc0c17dbe01b0c5c6fa30cef397fc1effc22b))


### Performance Improvements

* **habillage:** render at the source size and copy the middle, start at the first words ([#111](https://github.com/thesadaproject/sada/issues/111)) ([7f96e07](https://github.com/thesadaproject/sada/commit/7f96e07bce6986099bff06f06812666ff0337b26))

## [0.1.0-alpha.22](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.21...sada-v0.1.0-alpha.22) (2026-11-26)


### Bug Fixes

* **pipeline:** a failed ffmpeg render reports its error instead of crashing ([#108](https://github.com/thesadaproject/sada/issues/108)) ([29eb96f](https://github.com/thesadaproject/sada/commit/29eb96fc6cc3d1e3432c1f372e863676506a9736))
* **web:** optimistic state for the Régie and the sheets, no more button rollback ([#100](https://github.com/thesadaproject/sada/issues/100)) ([f2e6b4b](https://github.com/thesadaproject/sada/commit/f2e6b4b3382a4a2c3d15212daea5638bd98dec1c))

## [0.1.0-alpha.21](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.20...sada-v0.1.0-alpha.21) (2026-11-26)


### Features

* **live:** the studio composes its own picture, the server keeps the state ([#101](https://github.com/thesadaproject/sada/issues/101)) ([0326206](https://github.com/thesadaproject/sada/commit/0326206458a1ef3d3b46a517aa22cffda468f531))

## [0.1.0-alpha.20](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.19...sada-v0.1.0-alpha.20) (2026-11-26)


### Features

* **stream:** broadcast quality per mosque (720p/1080p, bit rate, frame rate) ([#98](https://github.com/thesadaproject/sada/issues/98)) ([19165c2](https://github.com/thesadaproject/sada/commit/19165c24fdd78c6a57a45b2c2f4428dc90112d63))
* **tools:** migrate a mosque's screens, back office files and screen_texts to production ([#97](https://github.com/thesadaproject/sada/issues/97)) ([c4e35db](https://github.com/thesadaproject/sada/commit/c4e35dbf72d215298cb2083df84035cca5042936))

## [0.1.0-alpha.19](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.18...sada-v0.1.0-alpha.19) (2026-11-26)


### Performance Improvements

* **encoder:** re-read PNG layers at 5 i/s instead of 25 ([#92](https://github.com/thesadaproject/sada/issues/92)) ([f62e4d1](https://github.com/thesadaproject/sada/commit/f62e4d1c4dee54f1b10c9038686a2889cee68859))

## [0.1.0-alpha.18](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.17...sada-v0.1.0-alpha.18) (2026-11-25)


### Bug Fixes

* **regie:** address review findings on the control room, setup mode and custom scenes ([#90](https://github.com/thesadaproject/sada/issues/90)) ([b95981e](https://github.com/thesadaproject/sada/commit/b95981e5fcaef2f2d6226f361d61dac128584838))

## [0.1.0-alpha.17](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.16...sada-v0.1.0-alpha.17) (2026-11-25)


### Features

* **regie:** serve the engine-drawn overlay layer to Studio ([#88](https://github.com/thesadaproject/sada/issues/88)) ([d86405f](https://github.com/thesadaproject/sada/commit/d86405f0f2d51cafa5a7aa59c340d50f30356aa9))

## [0.1.0-alpha.16](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.15...sada-v0.1.0-alpha.16) (2026-11-25)


### Features

* **regie:** control room — scenes, transitions, overlays, audio and the device routes the console calls ([#86](https://github.com/thesadaproject/sada/issues/86)) ([2ff5469](https://github.com/thesadaproject/sada/commit/2ff546927e46a09085a6812029dc3489434cb416))

## [0.1.0-alpha.15](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.14...sada-v0.1.0-alpha.15) (2026-11-23)


### Features

* **web:** native dialog, confirmations, tooltips, lazy routes, polling pause ([#83](https://github.com/thesadaproject/sada/issues/83)) ([56fbe34](https://github.com/thesadaproject/sada/commit/56fbe343365ed29d2d667673b26e59c341cf19ed))

## [0.1.0-alpha.14](https://github.com/thesadaproject/sada/compare/sada-v0.1.0-alpha.13...sada-v0.1.0-alpha.14) (2026-11-22)


### Features

* **ui:** paquet @sada/ui + Storybook (lot A) ([#79](https://github.com/thesadaproject/sada/issues/79)) ([c529b81](https://github.com/thesadaproject/sada/commit/c529b8163c584da4e19345c9cd90a10aae18911f))

## [0.1.0-alpha.13](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.12...sada-v0.1.0-alpha.13) (2026-11-21)


### Features

* **studio:** paired devices, single publisher per mosque, WHIP auth and Studio lives in the orchestrator ([#74](https://github.com/sadakhutbah/sada/issues/74)) ([f0a8763](https://github.com/sadakhutbah/sada/commit/f0a876334d44ea5dee4ab618bafd8623a133c348))


### Bug Fixes

* **orchestrator:** keep retrying the back office at start instead of running without config ([#76](https://github.com/sadakhutbah/sada/issues/76)) ([af1f433](https://github.com/sadakhutbah/sada/commit/af1f43377accd83df6c01fe663389ae76c44b3e0))

## [0.1.0-alpha.12](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.11...sada-v0.1.0-alpha.12) (2026-11-21)


### Features

* **prayer-screen:** content hash in asset file names ([#72](https://github.com/sadakhutbah/sada/issues/72)) ([7d96905](https://github.com/sadakhutbah/sada/commit/7d9690546c21e55ad9ba2a5f30db61f763930f70))

## [0.1.0-alpha.11](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.10...sada-v0.1.0-alpha.11) (2026-11-21)


### Bug Fixes

* **prayer-screen:** phone layout fits on one screen, no scrolling ([#70](https://github.com/sadakhutbah/sada/issues/70)) ([46be315](https://github.com/sadakhutbah/sada/commit/46be315e1a866154c56207a30ad07a85aaa26c8d))

## [0.1.0-alpha.10](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.9...sada-v0.1.0-alpha.10) (2026-11-21)


### Features

* **prayer-times:** public screen in the manner of a mosque display ([#68](https://github.com/sadakhutbah/sada/issues/68)) ([9f02d3c](https://github.com/sadakhutbah/sada/commit/9f02d3cde967eca294709cd0883247b2e75194ba))

## [0.1.0-alpha.9](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.8...sada-v0.1.0-alpha.9) (2026-11-20)


### Features

* **edge:** prepare the Cloudflare proxy, ingest host and chunked video upload ([36e505d](https://github.com/sadakhutbah/sada/commit/36e505d542fc66994361c785de3e9c5e80238809))

## [0.1.0-alpha.8](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.7...sada-v0.1.0-alpha.8) (2026-11-20)


### Features

* **monitoring:** scrape kubelet/cAdvisor for pod CPU and memory panels ([#60](https://github.com/sadakhutbah/sada/issues/60)) ([23a2bab](https://github.com/sadakhutbah/sada/commit/23a2bab3c9ac43fec4a0140e2407506479f53e88))
* **prayer-times:** own prayer-time sources, calculated and manual, independent of Mawaqit ([#62](https://github.com/sadakhutbah/sada/issues/62)) ([878ec14](https://github.com/sadakhutbah/sada/commit/878ec1451b0889f0d2cfe5ebf659e486cf1c22bc))

## [0.1.0-alpha.7](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.6...sada-v0.1.0-alpha.7) (2026-11-20)


### Features

* **telemetry:** export the post-live pipeline's LLM and transcription calls ([#58](https://github.com/sadakhutbah/sada/issues/58)) ([00f57e2](https://github.com/sadakhutbah/sada/commit/00f57e2db502bd06e2f47f0987d12dcd5d70782e))

## [0.1.0-alpha.6](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.5...sada-v0.1.0-alpha.6) (2026-11-20)


### Bug Fixes

* **monitoring:** allow the application's metric labels in the collector ([#56](https://github.com/sadakhutbah/sada/issues/56)) ([4a80301](https://github.com/sadakhutbah/sada/commit/4a80301bfc574226eb0e494fed6c81fd0e83bc77))
* **monitoring:** expose mosque label and align dashboard with real metrics ([#54](https://github.com/sadakhutbah/sada/issues/54)) ([b01fdc1](https://github.com/sadakhutbah/sada/commit/b01fdc1f6c4f6fd95bb3c7c35bffb8f02a76dbfe))
* **telemetry:** label back-office jobs and LLM calls with their mosque ([#57](https://github.com/sadakhutbah/sada/issues/57)) ([3db1cc6](https://github.com/sadakhutbah/sada/commit/3db1cc6d40eb0069f6ddc5f0f5f9526240620146))

## [0.1.0-alpha.5](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.4...sada-v0.1.0-alpha.5) (2026-11-19)


### Features

* **infra:** optional private monitoring VM (Tailscale only) ([#51](https://github.com/sadakhutbah/sada/issues/51)) ([613dc80](https://github.com/sadakhutbah/sada/commit/613dc80932f1e25f1f31665e70ad9d9047661dda))
* OpenTelemetry metrics and traces (opt-in) ([#52](https://github.com/sadakhutbah/sada/issues/52)) ([50e1000](https://github.com/sadakhutbah/sada/commit/50e10002f115c48b4e0ec571d5f58f2560a14c55))

## [0.1.0-alpha.4](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.3...sada-v0.1.0-alpha.4) (2026-11-19)


### Miscellaneous Chores

* release 0.1.0-alpha.4 ([93af734](https://github.com/sadakhutbah/sada/commit/93af7344b7b7478aede10d5dec5eba8039fc9937))

## [0.1.0-alpha.3](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.2...sada-v0.1.0-alpha.3) (2026-11-19)


### Miscellaneous Chores

* release 0.1.0-alpha.3 ([8a84f39](https://github.com/sadakhutbah/sada/commit/8a84f3915ef647c1208b66798341292b3aaf399c))

## [0.1.0-alpha.2](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.1...sada-v0.1.0-alpha.2) (2026-11-19)


### Features

* align transcript export on the dressed video (timing=video|raw) ([#35](https://github.com/sadakhutbah/sada/issues/35)) ([8698713](https://github.com/sadakhutbah/sada/commit/869871307ebb34029d40b3f39bcf4d43121a286e))
* export khutba transcript as .txt and .srt ([#33](https://github.com/sadakhutbah/sada/issues/33)) ([8d15d79](https://github.com/sadakhutbah/sada/commit/8d15d79bd8be1b67f7c96052bf9bd0e72493d8cb))

## [0.1.0-alpha.1](https://github.com/sadakhutbah/sada/compare/sada-v0.1.0-alpha.0...sada-v0.1.0-alpha.1) (2026-11-18)


### Features

* **backoffice:** download sermon subtitles as .srt per language ([3b60b55](https://github.com/sadakhutbah/sada/commit/3b60b5567e26a621cdc5762f5769615ddb4c666a))
* **backoffice:** serve sermon subtitles as inline WebVTT ([009bc62](https://github.com/sadakhutbah/sada/commit/009bc62e9821c7cf81f6d0d9ac9d91f3f20fc40d))
* **backoffice:** show the dressed video by default on the session page, raw kept as history ([d885251](https://github.com/sadakhutbah/sada/commit/d88525107a6913fa074ff3f862229d723632542a))
* **backoffice:** up-to-date line, branded video state, publication failure, menu failure badge ([#3](https://github.com/sadakhutbah/sada/issues/3)) ([a6ee35a](https://github.com/sadakhutbah/sada/commit/a6ee35a2ab0c47cc7f67b9dfea5cb3f177ba5625))
* Docker image and Compose for hosted multi-mosque (receiver + one orchestrator per mosque) ([0c5d943](https://github.com/sadakhutbah/sada/commit/0c5d943db77fb33484dbc4af93a336d6d4a4d8d0))
* **habillage:** keep the current dressed video until the new render replaces it ([bf7faf7](https://github.com/sadakhutbah/sada/commit/bf7faf7e72c20b8c43fafb2ff7a5c60110f0fd10))
* **honorifics:** formules de respect par langue et par mode ; plus de glossaire en prompt Groq ([e17b65d](https://github.com/sadakhutbah/sada/commit/e17b65d331eeeeef549bdd53c90778fcb05e280a))
* Mawaqit times cached per mosque in the database, served to orchestrators ([113ea3e](https://github.com/sadakhutbah/sada/commit/113ea3e9458ef0871685c6d31dd93915673dcaac))
* orchestrator sends a programme copy to the receiver for in-console viewing ([74dcf62](https://github.com/sadakhutbah/sada/commit/74dcf62d8fe9e6087efa61804bb25a12a3b2e095))
* ORM session (SQLAlchemy) as the back office connection, ORM classes on every table ([bbb1495](https://github.com/sadakhutbah/sada/commit/bbb14953c82243d79d50a26e8bdf397694d81b48))
* per-mosque orchestrator token; shared token only for single-mosque instances ([1f749fd](https://github.com/sadakhutbah/sada/commit/1f749fd46c73a2fbec5eb9e598e20b9a10c69bb7))
* per-mosque processing and model settings ([98104ed](https://github.com/sadakhutbah/sada/commit/98104ed1c13b4ccdbfbe35a8f3180934778e5a91))
* per-mosque stream key checked by the back office for the stream receiver ([6e793bc](https://github.com/sadakhutbah/sada/commit/6e793bc6efb64afc4d4bf8b8177e1c5e4705f7d6))
* **pipeline:** build per-language SRT subtitles from the transcript ([767026b](https://github.com/sadakhutbah/sada/commit/767026b3be204111010e9402e5766f295cfe777e))
* **pipeline:** optional distant transcription for mosques without a GPU ([5995a4c](https://github.com/sadakhutbah/sada/commit/5995a4c6e21faa9794f95ca94cb7c3286f3c6dd4))
* **pipeline:** shared language measurement and repair passes ([3c7abc6](https://github.com/sadakhutbah/sada/commit/3c7abc61b6cbdb7fd425d40fb75de48a366fbe3b))
* platform administrator for shared settings (model, transcription) ([6448371](https://github.com/sadakhutbah/sada/commit/6448371cfa9063a33a2c6e96a8b5e28de3d677a8))
* PostgreSQL support (SADA_DATABASE_URL), SQLite stays the default ([ce16d18](https://github.com/sadakhutbah/sada/commit/ce16d183ad515cdc6cfd7407ccdc5581688e0645))
* **processing:** pipeline reports its current step; khutba state shows step n of N and stalls per step ([#4](https://github.com/sadakhutbah/sada/issues/4)) ([b7b2a34](https://github.com/sadakhutbah/sada/commit/b7b2a340de6389fa99d6e2712940bc0d9cd8f5cc))
* programme stored per mosque in the database, served to orchestrators ([289d789](https://github.com/sadakhutbah/sada/commit/289d789f2dd56fa443c08265e8f9fb07ba1fbf16))
* **screens:** customizable live banner (khutba/dars) via the imported template ([0914000](https://github.com/sadakhutbah/sada/commit/0914000dd597e7abf6857363f39134c75fec9b1e))
* **search:** multilingual search over transcripts, verses and meaning ([#12](https://github.com/sadakhutbah/sada/issues/12)) ([0d3f2d7](https://github.com/sadakhutbah/sada/commit/0d3f2d7fd64098333f8c95dd813a031ed35fdcd0))
* stream key issued from the back office, shown once, re-showing issues a new one ([9fdfa6c](https://github.com/sadakhutbah/sada/commit/9fdfa6cc39292f2985565b7eef0093f5176dd1e7))
* **subtitles:** every track covers the whole sermon ([e7ace56](https://github.com/sadakhutbah/sada/commit/e7ace56f7eb3e8e514ee8e8747f401d7b19d9f17))
* **users:** accounts created or reset by an admin must pick their own password at first sign-in ([49e6f02](https://github.com/sadakhutbah/sada/commit/49e6f0258d12f4b295d39830519064ba56ded64e))
* **users:** create and manage accounts from the back-office, per-account permissions, admin password reset ([67c4a33](https://github.com/sadakhutbah/sada/commit/67c4a33a5d2d8a94afc04dd6bb825e84865a0c35))
* versioned alpha releases and version shown in the console ([6daa87a](https://github.com/sadakhutbah/sada/commit/6daa87a92eedc7dc9505a410b26067bd1790a3f8))
* **web:** branding screen no longer embeds the rendered video, download only ([70b9faf](https://github.com/sadakhutbah/sada/commit/70b9faf1dc80e9b7d696f9ad8534e3d4b83b44b9))
* **web:** grouped top bar with central search ([#13](https://github.com/sadakhutbah/sada/issues/13)) ([4d16104](https://github.com/sadakhutbah/sada/commit/4d1610479613a215cd6089a25aaedfad35243010))
* **web:** offer subtitle downloads on the habillage screen ([c14a467](https://github.com/sadakhutbah/sada/commit/c14a467d98352b5e5e23e6c61e0e664940de9404))
* **web:** show sermon subtitles in the player with a CC button ([949736f](https://github.com/sadakhutbah/sada/commit/949736fdcc9173cbcec55ac86dd4bd8b781ce2bb))
* **web:** tabs, tooltips and dialogs answer the keyboard and screen readers ([79ddead](https://github.com/sadakhutbah/sada/commit/79ddead6ec67da990481af61829c938bd99d3998))


### Bug Fixes

* accept postgresql+psycopg URLs, drop per-test schemas after the suite ([7e8e016](https://github.com/sadakhutbah/sada/commit/7e8e016e8ac02f46036551b757fc061b204d18c6))
* **backoffice:** find ffmpeg outside PATH for clip rendering ([a4af458](https://github.com/sadakhutbah/sada/commit/a4af4581c9dd687560c04b8697cfdb8f725fc2a4))
* **honorifics:** plus aucune formule ajoutée après « Allah » ([4e1d8a0](https://github.com/sadakhutbah/sada/commit/4e1d8a055f541ab7cec7783463df662efd2b7a39))
* **llm:** retry on 429 and chunk the second translation pass (Groq free tier) ([e393f0d](https://github.com/sadakhutbah/sada/commit/e393f0dfe50ad19dcc4a3f3e015bca61670fc5bd))
* monitoring copy via a separate ffmpeg, no dummy default destination ([eb6bcc2](https://github.com/sadakhutbah/sada/commit/eb6bcc276a777ef416831e02b2f8e20ba6208717))
* **pipeline:** distant transcription measures the language and reruns the repair passes ([9e86594](https://github.com/sadakhutbah/sada/commit/9e8659411e508f15f3927b9d3e267cec6db2d1e1))
* **pipeline:** never accept a retranscribed hallucination ([0efd8d6](https://github.com/sadakhutbah/sada/commit/0efd8d6befaa74f5d52b5e484414b3d94dc605b7))
* retry the back office at start and replan the day when it answers ([605283b](https://github.com/sadakhutbah/sada/commit/605283bf541dbf69c4f4b719ac5edeab10911447))
* **screens:** embed the mosque logo in template pages rendered by the engine ([121a995](https://github.com/sadakhutbah/sada/commit/121a9958d288c93b5ac26c245d42fe6b018fd917))
* **search:** search-index reports sermons already up to date instead of a bare 0 ([5853fb1](https://github.com/sadakhutbah/sada/commit/5853fb1b62859260ce07ebd84b03c597cff43e6a))
* **subtitles:** correct known Whisper misspellings (fitra) and apostrophe spacing ([8885c5c](https://github.com/sadakhutbah/sada/commit/8885c5c80af79945dd9dd270fec49640edc1c8ee))
* **subtitles:** translate phonetic Arabic in the French track, drop repetition loops ([a922975](https://github.com/sadakhutbah/sada/commit/a922975d2a9997fb8bb578b5b5dcaa116fdeb8b7))
* **translate:** no empty catch-up call; test the batched catch-up ([17092b6](https://github.com/sadakhutbah/sada/commit/17092b667d3a128f22d08d0bfe2303f05d81ee91))
* **web:** bundle the brand fonts so the header stays on one line on Windows ([92a8c15](https://github.com/sadakhutbah/sada/commit/92a8c15e9602a289b1d0f9b25109468dd9b4fbf4))
* **web:** call the stream key useState before the early return; deploy fixes ([d81854c](https://github.com/sadakhutbah/sada/commit/d81854c7792c2f8d279679629badd408ba93dc22))
* **web:** header can no longer wrap on large screens ([416483f](https://github.com/sadakhutbah/sada/commit/416483f351c42cfc7cd78c0ced1074e64cd18e7c))
* **web:** opaque square app icon so iOS no longer shows white corners ([758e937](https://github.com/sadakhutbah/sada/commit/758e9371db157b88c843bd32a00dced742efc0b3))
* **web:** proper volume icons in the player ([2f9b9ca](https://github.com/sadakhutbah/sada/commit/2f9b9cac1dd8642cca96df0f9381a88e0b09cb22))
* **web:** transcription settings name the engine actually in use ([669a8f9](https://github.com/sadakhutbah/sada/commit/669a8f9ce8f26f7253f39ecad55568e75fcd5dca))


### Performance Improvements

* **habillage:** rendu par segments (tête et queue réencodées, milieu copié) ([f42fbbe](https://github.com/sadakhutbah/sada/commit/f42fbbeb68566f8532b9eb8217094d9b7b0663f1))
* x264 superfast, veryfast left no margin on moving scenes ([bbda7ad](https://github.com/sadakhutbah/sada/commit/bbda7ad253162951dd3bcf35696a1413b3c6ce9e))
