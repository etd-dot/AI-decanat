project('decanat-audio', 'c', 'cpp', version: '0.1.0', default_options: ['cpp_std=c++17', 'default_library=static', 'b_staticpic=true'])
if host_machine.system() == 'windows' and meson.get_compiler('cpp').get_id() == 'msvc'
  # WebRTC 1.3's LogStreamer DCHECK macros fail under MSVC's strict two-phase
  # lookup. Apply compatibility mode only inside this separate audio build.
  add_global_arguments('/Zc:twoPhase-', language: 'cpp')
endif
upstream = subproject('webrtc-audio-processing-1.3')
apm = upstream.get_variable('audio_processing_dep')
# Match the pinned library's configuration when including its internal AEC3 header.
aec_flags = upstream.get_variable('platform_cflags') + upstream.get_variable('os_cflags') + \
  upstream.get_variable('arch_cflags') + upstream.get_variable('apm_flags')
shared_library('decanat_audio', 'src/apm.cpp', dependencies: apm,
  cpp_args: aec_flags + ['-DNDEBUG', '-DDECANAT_LINEAR_AEC'], install: true)
