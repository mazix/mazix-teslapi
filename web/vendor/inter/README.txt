Inter — vendored UI font for the launcher (web/launcher/launcher.css)
===================================================================

Font:     Inter v4 (Google Fonts build "v20"), variable weight axis 100-900
          https://github.com/rsms/inter
Package:  @fontsource-variable/inter 5.3.0 (npm), files/…-wght-normal.woff2
Licence:  SIL Open Font License 1.1, see OFL.txt (the package's LICENSE)
Served:   /mx/vendor/inter/ — local, the car may have no internet.

Files
  inter-latin-wght-normal.woff2      Latin, Latin-1, ı, punctuation   48 KB
  inter-latin-ext-wght-normal.woff2  Latin Extended (ğ Ğ ş Ş İ …)     85 KB
  OFL.txt

launcher.css declares both with the package's unicode-range values, so the
browser fetches the latin-ext file only when a page shows such characters
(the Turkish UI). The latin file is preloaded by index.html.

Update: npm pack @fontsource-variable/inter@<version>, copy the two files
and LICENSE (as OFL.txt), and compare the unicode-range lines in the
package's wght.css with launcher.css. Keep the total under ~150 KB.
