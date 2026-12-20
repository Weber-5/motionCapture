# Corresponding video sources

MotionCapture for Windows uses seven replaceable FFmpeg 8.0.4 shared libraries under the GNU Lesser General Public License 2.1 or later. See `COPYING.LGPLv2.1`. PyAV 16.1.0 is built against their import libraries. Its separate BSD terms are in `PyAV-LICENSE.txt`.

The source bundle contains the original FFmpeg release tarball and signature, the original PyAV source distribution, the complete configuration flags, a unified diff of the only FFmpeg source change and the build scripts. `video.py` applies that diff's changes to the MSVC banner and linker detection in `configure` so non-English compiler output is recognized. It does not change any encoding or decoding routines. PyAV is unmodified. The script also checks the SHA-256 digests of the archives and of its build-only NASM and Make packages.

## Rebuild

Use a Windows x64 machine with Git for Windows, PowerShell 7, the Visual Studio C++ Build Tools, Windows SDK and a CPython 3.12 environment with headers and import libraries. From the unpacked archive, install the following packages in a disposable build environment and use a new short directory without spaces.

```powershell
uv venv --python 3.12 .build
uv pip install --python .build\Scripts\python.exe cython==3.2.4 setuptools==80.10.2 wheel==0.46.3 zstandard==0.25.0
.\.build\Scripts\python.exe video.py C:\MCVideoBuild
```

The effective configure line is `./configure --prefix="$PWD/../ffmpeg-sdk"` plus the arguments of `ffmpeg.flags`, followed by `make -j6` and `make install`. The release uses MSVC x64, shared linking, no GPL, nonfree, version-3-only components, networking or external codec libraries. It includes the MOV/MP4, Matroska and AVI demuxers, the Matroska muxer, MJPEG encoding and decoding, and H.264 and HEVC video decoding. Run `video.ps1` in the extracted working tree to rebuild modified libraries. Output DLLs are in `ffmpeg-sdk\bin`, the wheel in `av-16.1.0\dist`.

With MotionCapture closed, keep a backup and replace the corresponding DLLs in the installed `runtime` folder with ABI-compatible builds. No signature or hash lock is imposed on these seven libraries. For the complete host and engine build see [the MotionCapture project](https://github.com/Weber-5/motionCapture). FFmpeg's home is [ffmpeg.org](https://ffmpeg.org/) and its [release verification instructions](https://ffmpeg.org/download.html#pubkey) include the public signing key.
