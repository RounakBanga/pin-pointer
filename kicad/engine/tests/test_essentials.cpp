/*
 * The essentials of each chip: a bare chip lacks them all, a wired one none, and nothing already there is added twice.
 * usage: pp_test_essentials <model.json>
 */
#include "pp_model.h"

#include <iostream>

namespace
{
int failures = 0;

#define CHECK_EQ( a, b ) \
    do { if( !( ( a ) == ( b ) ) ) { ++failures; std::cerr << "FAIL " << __LINE__ << ": " #a " == " #b "\n"; } } while( 0 )

PP_PIN_FACTS pin( const std::string& aKey, std::vector<std::string> aLabels = {}, bool aPowered = false )
{
    return { aKey, aKey, std::move( aLabels ), aPowered };
}
} // namespace


int main( int argc, char** argv )
{
    if( argc != 2 )
    {
        std::cerr << "usage: pp_test_essentials <model.json>\n";
        return 2;
    }

    std::string error;
    auto        model = PP_MODEL::LoadFile( argv[1], &error );

    if( !model )
    {
        std::cerr << error << "\n";
        return 2;
    }

    const std::string esp = "ESP32-WROOM-32";
    const std::string cap100 = "capacitor:bypass_to_gnd:100nF-1µF";
    const std::string cap10u = "capacitor:bypass_to_gnd:1µF-10µF";

    // bare module: EN resistor and capacitor, two supply capacitors, boot switch, ground symbol
    std::vector<PP_PIN_FACTS> bare = { pin( "EN" ), pin( "VDD" ), pin( "GPIO0" ), pin( "GND" ), pin( "GPIO21" ) };
    CHECK_EQ( model->rules.Essentials( esp, bare ).size(), 6u );

    // a 4.7k pull-up counts as the pull-up; a 100nF on VDD does not replace the 10uF
    std::vector<PP_PIN_FACTS> partly = { pin( "EN", { "resistor:pullup:1k-4.7k", cap100 } ), pin( "VDD", { cap100 } ),
                                         pin( "GPIO0", { "switch:boot_select" } ), pin( "GND", {}, true ) };
    auto needs = model->rules.Essentials( esp, partly );
    CHECK_EQ( needs.size(), 1u );

    if( needs.size() == 1 )
    {
        CHECK_EQ( needs[0].label, cap10u );
        CHECK_EQ( needs[0].value, std::string( "10uF" ) );
        CHECK_EQ( needs[0].rail, std::string( "+3V3" ) );
    }

    std::vector<PP_PIN_FACTS> done = { pin( "EN", { "resistor:pullup:4.7k-10k", cap10u } ), pin( "VDD", { cap100, cap10u } ),
                                       pin( "GPIO0", { "switch:boot_select" } ), pin( "GND", {}, true ) };
    CHECK_EQ( model->rules.Essentials( esp, done ).size(), 0u );

    // one capacitor per supply pin, one bulk per chip
    std::vector<PP_PIN_FACTS> stm = { pin( "VDD" ), pin( "VDD" ), pin( "VDD" ) };
    CHECK_EQ( model->rules.Essentials( "STM32F103", stm ).size(), 4u );

    CHECK_EQ( model->rules.Essentials( "not a chip", bare ).size(), 0u );
    CHECK_EQ( model->rules.EssentialsSource( esp ).empty(), false );

    std::cout << ( failures ? "FAILED" : "OK" ) << ": essentials, " << failures << " failures\n";
    return failures ? 1 : 0;
}
