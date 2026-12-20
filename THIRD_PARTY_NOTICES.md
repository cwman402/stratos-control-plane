# Third-party notices

Stratos bundles the following third-party front-end assets in `web/assets/`. They remain under their own licenses.

| Component | Version | License | Copyright |
|---|---|---|---|
| xterm.js (`vendor/xterm.js`, `vendor/xterm.css`) | 5.5.0 | MIT | Copyright (c) 2017-2022 The xterm.js authors |
| @xterm/addon-fit (`vendor/addon-fit.js`) | 0.10.0 | MIT | Copyright (c) 2017-2022 The xterm.js authors |
| Lucide icons (`icons.svg`, generated as an SVG sprite) | current | ISC | Copyright (c) 2022 Lucide Contributors |
| Inter (`fonts/inter-latin.woff2`) | variable | SIL Open Font License 1.1 | Copyright (c) 2016 The Inter Project Authors |
| JetBrains Mono (`fonts/jetbrains-mono-latin.woff2`) | variable | SIL Open Font License 1.1 | Copyright (c) 2020 The JetBrains Mono Project Authors |

## License texts

### MIT License (xterm.js, @xterm/addon-fit)

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

### ISC License (Lucide)

Permission to use, copy, modify, and/or distribute this software for any purpose with or without fee is hereby granted, provided that the above copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

### SIL Open Font License 1.1 (Inter, JetBrains Mono)

The font files are licensed under the SIL Open Font License, Version 1.1. They may be used, studied, modified and redistributed freely as long as they are not sold by themselves. The full license text is available at https://openfontlicense.org.

## Python dependencies

Installed separately from `requirements.txt` (not vendored in this repository):

- FastAPI — MIT
- uvicorn — BSD-3-Clause
- httpx — BSD-3-Clause
- psutil — BSD-3-Clause
- pydantic — MIT
- websockets — BSD-3-Clause
- cryptography — Apache-2.0 OR BSD-3-Clause
