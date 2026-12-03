#include <cstdint>
#include <memory>
#include <modules/audio_processing/include/audio_processing.h>

#if defined(DECANAT_LINEAR_AEC)
#include <algorithm>
#include <array>
#include <cmath>
#include <modules/audio_processing/aec3/echo_canceller3.h>

namespace {
class LinearEchoControlFactory : public webrtc::EchoControlFactory {
public:
    std::unique_ptr<webrtc::EchoControl> Create(int rate, int render, int capture) override {
        auto config = webrtc::EchoCanceller3::CreateDefaultConfig(render, capture);
        config.filter.export_linear_aec_output = true;
        return std::make_unique<webrtc::EchoCanceller3>(config, rate, render, capture);
    }
};
} // namespace
#endif

#if defined(_WIN32)
#define DECANAT_API extern "C" __declspec(dllexport)
#else
#define DECANAT_API extern "C" __attribute__((visibility("default")))
#endif

struct DecanatAPM {
    rtc::scoped_refptr<webrtc::AudioProcessing> Processor;
    DecanatAPM() {
        webrtc::AudioProcessingBuilder Builder;
        webrtc::AudioProcessing::Config Config;
        Config.echo_canceller.enabled = true;
        Config.echo_canceller.mobile_mode = false;
#if defined(DECANAT_LINEAR_AEC)
        Builder.SetEchoControlFactory(std::make_unique<LinearEchoControlFactory>());
        Config.echo_canceller.export_linear_aec_output = true;
#endif
        Config.noise_suppression.enabled = true;
        Config.noise_suppression.level = webrtc::AudioProcessing::Config::NoiseSuppression::kHigh;
        Config.high_pass_filter.enabled = true;
        Processor = Builder.Create();
        Processor->ApplyConfig(Config);
    }
};

DECANAT_API void* decanat_apm_create() {
    try { return new DecanatAPM(); } catch (...) { return nullptr; }
}

// One 10 ms frame: 480 mono PCM16 render/capture samples at 48 kHz.
// Returns 160 cleaned capture samples at 16 kHz, suitable for the local VAD/ASR.
DECANAT_API int decanat_apm_process(void* Handle, const int16_t* Capture,
                                  const int16_t* Render, int DelayMs, int16_t* Clean) {
    if (!Handle || !Capture || !Render || !Clean) return -1;
    auto& APM = static_cast<DecanatAPM*>(Handle)->Processor;
    int16_t Reverse[480];
    const webrtc::StreamConfig Input(48000, 1), Output(16000, 1);
    int Result = APM->ProcessReverseStream(Render, Input, Input, Reverse);
    if (Result != 0) return Result;
    APM->set_stream_delay_ms(DelayMs);
    return APM->ProcessStream(Capture, Input, Output, Clean);
}

#if defined(DECANAT_LINEAR_AEC)
// Read the same capture block after linear echo removal but before strong suppression.
DECANAT_API int decanat_apm_speech_frame(void* Handle, const int16_t* Clean,
                                       float Weight, int16_t* Speech) {
    if (!Handle || !Clean || !Speech || !(Weight >= 0.f && Weight <= 1.f)) return -1;
    std::array<float, 160> Linear;
    auto& APM = static_cast<DecanatAPM*>(Handle)->Processor;
    if (!APM->GetLinearAecOutput({&Linear, 1})) return -2;
    for (size_t Sample = 0; Sample < Linear.size(); ++Sample) {
        const float Mixed = Clean[Sample] * (1.f - Weight) + Linear[Sample] * Weight;
        Speech[Sample] = static_cast<int16_t>(std::lround(std::clamp(Mixed, -32768.f, 32767.f)));
    }
    return 0;
}
#endif

DECANAT_API void decanat_apm_destroy(void* Handle) { delete static_cast<DecanatAPM*>(Handle); }
