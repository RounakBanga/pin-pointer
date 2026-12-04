/*
 * This program source code file is part of KiCad, a free EDA CAD application.
 *
 * Copyright The KiCad Developers, see AUTHORS.txt for contributors.
 *
 * This program is free software: you can redistribute it and/or modify it
 * under the terms of the GNU General Public License as published by the
 * Free Software Foundation, either version 3 of the License, or (at your
 * option) any later version.
 *
 * This program is distributed in the hope that it will be useful, but
 * WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License along
 * with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

#include "pp_roles.h"
#include "pp_text.h"

#include <regex>

namespace PP_ROLES
{
namespace
{
const std::vector<std::regex>& positivePatterns()
{
    static const std::vector<std::regex> patterns = [] {
        std::vector<std::regex> p;

        for( const char* src : { R"(^\+?3\.?3V)", R"(^3V3)", R"(^\+3V3)", R"(^\+?5V)", R"(^5V)", R"(^VCC)",
                                 R"(^VDD)", R"(^VBUS)", R"(^VBAT)", R"(^\+12V)", R"(^\+9V)", R"(^V_)", R"(^\+)" } )
        {
            p.emplace_back( src, std::regex::ECMAScript | std::regex::icase );
        }

        return p;
    }();

    return patterns;
}

const std::vector<std::regex>& groundPatterns()
{
    static const std::vector<std::regex> patterns = [] {
        std::vector<std::regex> p;

        for( const char* src : { R"(^GND)", R"(^DGND)", R"(^AGND)", R"(^VSS)", R"(^GNDA)" } )
            p.emplace_back( src, std::regex::ECMAScript | std::regex::icase );

        return p;
    }();

    return patterns;
}

bool matchesAny( const std::vector<std::regex>& aPatterns, std::string_view aName )
{
    std::string name( aName );

    for( const std::regex& re : aPatterns )
    {
        if( std::regex_search( name, re ) )
            return true;
    }

    return false;
}
} // namespace


bool IsPositiveRail( std::string_view aNetName )
{
    return matchesAny( positivePatterns(), aNetName );
}


bool IsGround( std::string_view aNetName )
{
    return matchesAny( groundPatterns(), aNetName );
}


std::string InferRole( std::string_view aFamily, std::string_view aRef, std::string_view aValue,
                       const std::vector<PP_OTHER_NET>& aOtherNets, int aTargetNetMembers )
{
    bool otherOnPositive = false;
    bool otherOnGnd = false;
    bool otherOnSignal = false;
    bool anyPowerRail = false;

    for( const PP_OTHER_NET& n : aOtherNets )
    {
        otherOnPositive |= IsPositiveRail( n.name );
        otherOnGnd |= IsGround( n.name );
        otherOnSignal |= ( !n.isPowerRail && !n.nameIsAuto );
        anyPowerRail |= n.isPowerRail;
    }

    if( aFamily == "resistor" )
    {
        if( otherOnPositive && !otherOnGnd )
            return "pullup";

        if( otherOnGnd && !otherOnPositive )
            return "pulldown";

        if( otherOnSignal )
            return "series";

        if( aTargetNetMembers >= 3 )
            return "divider_leg";

        return "series";
    }

    if( aFamily == "capacitor" )
    {
        if( otherOnGnd )
            return "bypass_to_gnd";

        if( otherOnSignal )
            return "series_ac";

        return "bypass_to_gnd";
    }

    if( aFamily == "inductor" || aFamily == "ferrite" )
        return anyPowerRail ? "rail_filter" : "series";

    if( aFamily == "diode" || aFamily == "tvs_esd" )
        return ( otherOnGnd || otherOnPositive ) ? "esd_protection" : "clamp";

    if( aFamily == "led" )
        return "indicator";

    if( aFamily == "crystal" )
        return "clock_source";

    if( aFamily == "switch" )
    {
        std::string combined = PP_TEXT::Lower( aRef ) + " " + PP_TEXT::Lower( aValue );

        if( PP_TEXT::Contains( combined, "reset" ) || PP_TEXT::Contains( combined, "rst" ) )
            return "reset_button";

        if( PP_TEXT::Contains( combined, "boot" ) )
            return "boot_select";

        return "user_button";
    }

    if( aFamily == "connector" )
        return "header_breakout";

    if( aFamily == "ic" || aFamily == "sensor" || aFamily == "module" )
        return "peripheral";

    if( aFamily == "transistor" )
        return "switch";

    return "other";
}


std::string LabelFull( std::string_view aFamily, std::string_view aPartKey, std::string_view aRole,
                       std::string_view aValueBucket )
{
    if( aFamily == "ic" || aFamily == "sensor" || aFamily == "module" )
        return std::string( aPartKey ) + ":" + std::string( aRole );

    std::string l1 = std::string( aFamily ) + ":" + std::string( aRole );

    if( !aValueBucket.empty() && aValueBucket != "unknown" )
        return l1 + ":" + std::string( aValueBucket );

    return l1;
}
} // namespace PP_ROLES
