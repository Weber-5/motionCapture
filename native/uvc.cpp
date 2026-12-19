// One Windows Media Foundation video source per child. No audio device is activated.
// stdout is a private pipe to Python. The device link is never used as a friendly name.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <mfapi.h>
#include <mferror.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <dshow.h>
#include <wrl/client.h>
#include <fcntl.h>
#include <io.h>

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

using Microsoft::WRL::ComPtr;
constexpr DWORD VIDEO_INDEX = static_cast<DWORD>(MF_SOURCE_READER_FIRST_VIDEO_STREAM);

static void check(HRESULT hr, const char* what) {
    if (FAILED(hr)) {
        std::ostringstream msg;
        if (hr == E_ACCESSDENIED) msg << "Access denied. Check Windows camera privacy. ";
        if (hr == MF_E_VIDEO_RECORDING_DEVICE_PREEMPTED || hr == MF_E_VIDEO_DEVICE_LOCKED ||
            hr == HRESULT_FROM_WIN32(ERROR_BUSY) || hr == HRESULT_FROM_WIN32(ERROR_SHARING_VIOLATION))
            msg << "Device busy. Close other camera applications. ";
        if (hr == MF_E_VIDEO_RECORDING_DEVICE_INVALIDATED ||
            hr == HRESULT_FROM_WIN32(ERROR_DEVICE_NOT_CONNECTED))
            msg << "Disconnected. Check the USB port. ";
        msg << what << " (HRESULT 0x" << std::hex << static_cast<unsigned long>(hr) << ")";
        throw std::runtime_error(msg.str());
    }
}

static std::wstring attribute(IMFAttributes* a, REFGUID key) {
    UINT32 length = 0;
    check(a->GetStringLength(key, &length), "Read device metadata");
    std::wstring s(length + 1, 0);
    check(a->GetString(key, s.data(), length + 1, nullptr), "Read device name");
    s.resize(length);
    return s;
}

static std::string utf8(const std::wstring& s) {
    const int size = static_cast<int>(s.size());
    std::string r(WideCharToMultiByte(CP_UTF8, 0, s.data(), size, nullptr, 0, nullptr, nullptr), 0);
    WideCharToMultiByte(CP_UTF8, 0, s.data(), size, r.data(),
                        static_cast<int>(r.size()), nullptr, nullptr);
    for (char& c : r) if (c == '\t' || c == '\r' || c == '\n') c = ' ';
    return r;
}

static std::vector<ComPtr<IMFActivate>> enumerate() {
    ComPtr<IMFAttributes> config;
    check(MFCreateAttributes(&config, 1), "Create enumeration options");
    check(config->SetGUID(MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE,
                          MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_GUID), "Select video");
    IMFActivate** raw = nullptr;
    UINT32 count = 0;
    check(MFEnumDeviceSources(config.Get(), &raw, &count), "Enumerate webcams");
    std::vector<ComPtr<IMFActivate>> result(count);
    for (UINT32 i = 0; i < count; ++i) result[i].Attach(raw[i]);
    CoTaskMemFree(raw);
    return result;
}

struct Source {
    ComPtr<IMFMediaSource> media;
    ComPtr<IMFSourceReader> reader;
    bool yuy2 = false;
    UINT32 stride = 1920 * 2;
    ~Source() {
        reader.Reset();
        if (media) media->Shutdown();
    }
};

// Never treat a nearby number such as 29.96 as a supported nominal rate.
enum class Mode { unsupported, mjpeg, yuy2 };

static Mode describe(IMFMediaType* type, const char* kind) {
    UINT32 w = 0, h = 0, n = 0, d = 0;
    GUID format{};
    type->GetGUID(MF_MT_SUBTYPE, &format);
    MFGetAttributeSize(type, MF_MT_FRAME_SIZE, &w, &h);
    MFGetAttributeRatio(type, MF_MT_FRAME_RATE, &n, &d);
    const char* codec = format == MFVideoFormat_MJPG ? "MJPEG" :
        format == MFVideoFormat_YUY2 ? "YUY2" : format == MFVideoFormat_NV12 ? "NV12" :
        format == MFVideoFormat_H264 ? "H264" : "other";
    std::cout << kind << ' ' << codec << ' ' << w << ' ' << h << ' ' << n << ' ' << d << '\n';
    if (w != 1920 || h != 1080 || !d || (n != 30ULL * d && 1001ULL * n != 30000ULL * d))
        return Mode::unsupported;
    if (format == MFVideoFormat_MJPG) return Mode::mjpeg;
    return format == MFVideoFormat_YUY2 ? Mode::yuy2 : Mode::unsupported;
}

static void open_stream(Source& src, IMFActivate* device) {
    check(device->ActivateObject(IID_PPV_ARGS(&src.media)), "Open camera. Check privacy or device use");
    ComPtr<IMFAttributes> options;
    check(MFCreateAttributes(&options, 1), "Create source options");
    check(options->SetUINT32(MF_READWRITE_DISABLE_CONVERTERS, TRUE), "Disable conversions");
    check(MFCreateSourceReaderFromMediaSource(src.media.Get(), options.Get(), &src.reader), "Open reader");
    constexpr DWORD index = VIDEO_INDEX;
    constexpr DWORD all = static_cast<DWORD>(MF_SOURCE_READER_ALL_STREAMS);
    check(src.reader->SetStreamSelection(all, FALSE), "Deselect streams");
    check(src.reader->SetStreamSelection(index, TRUE), "Select video");
    std::vector<ComPtr<IMFMediaType>> candidates, raw;
    for (DWORD i = 0; ; ++i) {
        ComPtr<IMFMediaType> type;
        const HRESULT hr = src.reader->GetNativeMediaType(index, i, &type);
        if (hr == MF_E_NO_MORE_TYPES) break;
        check(hr, "Query native video modes");
        const Mode mode = describe(type.Get(), "M");
        if (mode == Mode::mjpeg) candidates.push_back(type);
        if (mode == Mode::yuy2) raw.push_back(type);
    }
    // Keep JPEG passthrough even when a USB driver lists YUY2 first.
    candidates.insert(candidates.end(), raw.begin(), raw.end());
    if (candidates.empty()) throw std::runtime_error("Native MJPEG or YUY2 1920x1080 at 30 fps unavailable");
    HRESULT selected = E_FAIL;
    for (auto& type : candidates) {
        selected = src.reader->SetCurrentMediaType(index, nullptr, type.Get());
        if (FAILED(selected)) continue;
        ComPtr<IMFMediaType> actual;
        check(src.reader->GetCurrentMediaType(index, &actual), "Read active video mode");
        const Mode active = describe(actual.Get(), "A");
        if (active == Mode::unsupported)
            throw std::runtime_error("Expected native MJPEG/YUY2 1920x1080 at 30 fps");
        src.yuy2 = active == Mode::yuy2;
        if (src.yuy2)
            src.stride = MFGetAttributeUINT32(actual.Get(), MF_MT_DEFAULT_STRIDE, 1920 * 2);
        std::cout.flush();
        return;
    }
    check(selected, "Select native MJPEG or YUY2");
}

// Standard UVC controls. Both Windows interfaces use bit 0 for auto and bit 1 for manual.
template<class Interface>
static bool control(Interface* api, long id, const char* name, const std::string& setting,
                    bool& comma, bool& rejected) {
    long lo, hi, step, def, caps, value, flags;
    if (!api || FAILED(api->GetRange(id, &lo, &hi, &step, &def, &caps))
             || FAILED(api->Get(id, &value, &flags))) return false;
    step = std::max(1L, step);
    if (!setting.empty()) {
        bool automatic = setting == "auto";
        long requested = automatic ? value : std::stol(setting);
        const long mode = automatic ? 1 : 2;
        bool allowed = (caps & mode) &&
            (automatic || (lo <= requested && requested <= hi && (requested - lo) % step == 0));
        if (!allowed || FAILED(api->Set(id, requested, mode))) rejected = true;
        if (FAILED(api->Get(id, &value, &flags))) return false;
        if (!(flags & mode) || (!automatic && value != requested)) rejected = true;
    }
    if (comma) std::cout << ',';
    comma = true;
    std::cout << '"' << name << "\":{\"min\":" << lo << ",\"max\":" << hi
              << ",\"step\":" << step << ",\"value\":" << value << ",\"auto\":" << bool(flags & 1)
              << ",\"can_auto\":" << bool(caps & 1) << ",\"can_manual\":" << bool(caps & 2) << "}";
    return true;
}

static void report(Source& src, const std::string& command) {
    ComPtr<IAMCameraControl> lens;
    ComPtr<IAMVideoProcAmp> image;
    src.media.As(&lens);
    src.media.As(&image);
    std::istringstream request(command);
    std::string key, setting;
    request >> key >> setting;
    bool comma = false, rejected = false;
    std::cout << std::boolalpha << "C {";
    bool exposure = control(lens.Get(), CameraControl_Exposure, "exposure",
                            key == "exposure" ? setting : "", comma, rejected);
    bool gain = control(image.Get(), VideoProcAmp_Gain, "gain",
                        key == "gain" ? setting : "", comma, rejected);
    bool white = control(image.Get(), VideoProcAmp_WhiteBalance, "white_balance",
                         key == "white_balance" ? setting : "", comma, rejected);
    std::cout << "}\n";
    if (rejected || (key == "exposure" && !exposure) || (key == "gain" && !gain)
                 || (key == "white_balance" && !white)) {
        std::cout << "W Setting rejected or readback does not match: " << key << "\n";
    }
    std::cout.flush();
}

static bool commands(Source& src, std::string& pending) {
    HANDLE pipe = GetStdHandle(STD_INPUT_HANDLE);
    DWORD n = 0, read = 0;
    if (!PeekNamedPipe(pipe, nullptr, 0, nullptr, &n, nullptr)) return false;
    if (n) {
        char buffer[256];
        if (!ReadFile(pipe, buffer, std::min(n, DWORD(sizeof buffer)), &read, nullptr)) return false;
        pending.append(buffer, read);
        size_t end;
        while ((end = pending.find('\n')) != std::string::npos) {
            auto cmd = pending.substr(0, end);
            pending.erase(0, end + 1);
            if (cmd == "stop") return false;
            report(src, cmd);
        }
        if (pending.size() > 256) throw std::runtime_error("Invalid control request");
    }
    return true;
}

static LONGLONG host_ns() {
    LARGE_INTEGER ticks, freq;
    QueryPerformanceCounter(&ticks);
    QueryPerformanceFrequency(&freq);
    constexpr LONGLONG unit = 1000000000;
    return ticks.QuadPart / freq.QuadPart * unit +
           ticks.QuadPart % freq.QuadPart * unit / freq.QuadPart;
}

static void pump(Source& src) {
    std::string pending;
    bool first = true;
    while (commands(src, pending)) {
        DWORD flags = 0;
        LONGLONG pts = 0;
        ComPtr<IMFSample> sample;
        check(src.reader->ReadSample(VIDEO_INDEX, 0,
                                     nullptr, &flags, &pts, &sample), "Read video frame");
        const auto arrival = host_ns();
        if (flags & (MF_SOURCE_READERF_ERROR | MF_SOURCE_READERF_ENDOFSTREAM |
                     MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED | MF_SOURCE_READERF_NATIVEMEDIATYPECHANGED)) {
            throw std::runtime_error("Stream stopped or format changed");
        }
        if (!sample) continue;
        if (first) {
            report(src, "get");
            first = false;
        }
        ComPtr<IMFMediaBuffer> data;
        check(sample->ConvertToContiguousBuffer(&data), "Get video buffer");
        BYTE* pixels = nullptr;
        DWORD size = 0;
        check(data->Lock(&pixels, nullptr, &size), "Lock video frame");
        std::cout << (src.yuy2 ? "Y " : "F ") << pts * 100LL << " " << arrival << " " << size;
        if (src.yuy2) std::cout << " " << (size == 1920 * 1080 * 2 ? 1920 * 2 : src.stride);
        std::cout << "\n";
        std::cout.write(reinterpret_cast<const char*>(pixels), size);
        data->Unlock();
        if (!std::cout.flush()) return;
    }
}

static void run(int argc, wchar_t** argv) {
    const bool list = argc == 2 && std::wstring(argv[1]) == L"--list";
    const bool probe = argc == 3 && std::wstring(argv[1]) == L"--probe";
    if (!list && !probe && !(argc == 3 && std::wstring(argv[1]) == L"--stream"))
        throw std::runtime_error("Expected --list, --probe LINK or --stream LINK");
    for (const auto& d : enumerate()) {
        auto link = attribute(d.Get(), MF_DEVSOURCE_ATTRIBUTE_SOURCE_TYPE_VIDCAP_SYMBOLIC_LINK);
        if (list) {
            std::cout << utf8(attribute(d.Get(), MF_DEVSOURCE_ATTRIBUTE_FRIENDLY_NAME))
                      << '\t' << utf8(link) << '\n';
        } else if (link == argv[2]) {
            Source src;
            open_stream(src, d.Get());
            if (!probe) pump(src);
            return;
        }
    }
    if (!list) throw std::runtime_error("Selected camera is no longer connected");
}

int wmain(int argc, wchar_t** argv) {
    _setmode(_fileno(stdout), _O_BINARY);
    int result = 0;
    bool com = false, mf = false;
    try {
        check(CoInitializeEx(nullptr, COINIT_MULTITHREADED), "Initialize COM");
        com = true;
        check(MFStartup(MF_VERSION), "Initialize Media Foundation");
        mf = true;
        run(argc, argv);
    } catch (const std::exception& e) {
        std::cout << "E " << e.what() << std::endl;
        result = 1;
    }
    if (mf) MFShutdown();
    if (com) CoUninitialize();
    return result;
}
