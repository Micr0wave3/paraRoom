# paraRoom firmware, XCommon CMake (XTC tools 15.3 or newer).
#   cmake -G "Unix Makefiles" -B build
#   xmake -C build
#   xflash --factory bin/paraRoom.xe --boot-partition-size 0x100000 --data <empty 256 KB file>
#   (the data partition holds two 68 KB profile slots and the settings log: 144 KB)
cmake_minimum_required(VERSION 3.21)
include($ENV{XMOS_CMAKE_PATH}/xcommon.cmake)
project(paraRoom)

set(APP_HW_TARGET ${CMAKE_CURRENT_LIST_DIR}/src/paraRoom.xn)

# Library versions this code was written against; check the XMOS GitHub releases and bump.
set(APP_DEPENDENT_MODULES "lib_xud(2.4.0)"
                          "lib_i2s(6.0.0)"
                          "lib_i2c(6.4.0)"
                          "lib_sw_pll(2.3.0)"
                          "lib_xcore_math(2.4.0)")

set(APP_COMPILER_FLAGS -O2
                       -g
                       -report
                       -Wall
                       -lquadflash
                       -DXUD_CORE_CLOCK=600
                       -DPR_FIR_XMATH)         # FIR on the VPU (core/pr_fir.c); without it 4096 taps won't keep up

set(APP_INCLUDES src src/core)

# Host-only sources (unit tests) live outside src/ and are not part of the xcore build.
XMOS_REGISTER_APP()
