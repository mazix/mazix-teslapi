three.js — vendored for the launcher hero (web/launcher/hero.js)
=================================================================

Package:  three 0.187.0 (r187) from npm — https://github.com/mrdoob/three.js
Licence:  MIT, see LICENSE (copied unchanged from the package)
Served:   /mx/vendor/three/ (module 15 copies web/vendor/ to the web root).
          The launcher's import map maps "three" to three.module.min.js.
          Everything is local: the car may have no internet.

Files
  three.module.min.js   WebGLRenderer & co.; imports ./three.core.min.js
  three.core.min.js     the shared core (since r171 the module build is split)
  LICENSE

Since r18x upstream publishes no minified builds (neither on npm nor in the
git tag), so these two files are the package's own build/three.module.js and
build/three.core.js minified with terser 5.51.2 — nothing else changed, the
@license banner is kept. The only edit is the import path of the core file
('./three.core.js' → './three.core.min.js', 2 places).

  source sha256 (npm three@0.187.0)
    104f56145899722094556490d787aae0617cc2fc3382f31df02d724ea1aee341  build/three.module.js
    613e370f76638fdef83926642bf256dc9615684922de1ce1f63a8583e5d78578  build/three.core.js
  result sha256 (reproducible: same output on every run)
    6b5c92fa827ec21fc9cbcd0a54ff5fd153bd90e86d7ce9bbea9bd9c29ec95468  three.module.min.js
    b9c27899329d4733334570329d070e93cbbb1aadbabd05075726c7c886c88739  three.core.min.js

Update (in a scratch directory, never inside this repo)
  npm pack three@<version> && tar -xzf three-<version>.tgz
  npm i terser@5.51.2       # or a newer terser
  npx terser package/build/three.core.js --module --compress --mangle \
      --comments some -o three.core.min.js
  sed "s#from './three.core.js';#from './three.core.min.js';#g" package/build/three.module.js \
    | npx terser --module --compress --mangle --comments some -o three.module.min.js
  grep -o 'from"./[^"]*"' three.module.min.js | sort | uniq -c   # only ./three.core.min.js
  cp three.module.min.js three.core.min.js package/LICENSE <repo>/web/vendor/three/
Then check the launcher (hero glitch, ?glitch=0.8&seed=3) and update the
version / hashes above. hero.js uses core classes only (no addons).
