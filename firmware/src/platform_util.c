/* Clock helper (tile 1). */
#include <xs1.h>
#include <platform.h>

#include "sw_pll.h"     /* lib_sw_pll */

#include "board.h"
#include "glue.h"

void plat_mclk_start(void)
{
    /* Application PLL from the 24 MHz crystal, output on X1D11 (the only app-PLL output pin).
     * The same pin is read back by tile 1 as the MCLK port that clocks the I2S master. */
    sw_pll_fixed_clock(MCLK_FREQ);
}
