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

#include "pp_normalize.h"
#include "pp_text.h"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <utility>
#include <vector>

namespace PP_NORMALIZE
{
namespace
{
bool isDigit( char c )
{
    return c >= '0' && c <= '9';
}

/// normalize_unicode(): micro signs -> 'u', Greek Omega -> "ohm".
std::string normalizeUnicode( std::string aText )
{
    aText = PP_TEXT::ReplaceAll( std::move( aText ), "\xC2\xB5", "u" );   // U+00B5
    aText = PP_TEXT::ReplaceAll( std::move( aText ), "\xCE\xBC", "u" );   // U+03BC
    aText = PP_TEXT::ReplaceAll( std::move( aText ), "\xCE\xA9", "ohm" ); // U+03A9
    return aText;
}

/// re.sub(r'[Ωohm\s]', '', s, flags=re.IGNORECASE): drops o, h, m (any case), Omega forms and whitespace.
std::string stripOhmChars( const std::string& aText )
{
    std::string out;
    out.reserve( aText.size() );

    for( size_t i = 0; i < aText.size(); ++i )
    {
        unsigned char c = static_cast<unsigned char>( aText[i] );

        if( c == 'o' || c == 'O' || c == 'h' || c == 'H' || c == 'm' || c == 'M' || c == ' ' || c == '\t'
            || c == '\n' || c == '\r' || c == '\f' || c == '\v' )
        {
            continue;
        }

        // U+03A9 / U+03C9 (Omega, omega) and U+2126 (ohm sign)
        if( c == 0xCE && i + 1 < aText.size() && static_cast<unsigned char>( aText[i + 1] ) == 0xA9 )
        {
            ++i;
            continue;
        }

        if( c == 0xCF && i + 1 < aText.size() && static_cast<unsigned char>( aText[i + 1] ) == 0x89 )
        {
            ++i;
            continue;
        }

        if( c == 0xE2 && i + 2 < aText.size() && static_cast<unsigned char>( aText[i + 1] ) == 0x84
            && static_cast<unsigned char>( aText[i + 2] ) == 0xA6 )
        {
            i += 2;
            continue;
        }

        out.push_back( static_cast<char>( c ) );
    }

    return out;
}

double resistorMultiplier( char c )
{
    switch( c )
    {
    case 'R': case 'r': return 1.0;
    case 'K': case 'k': return 1e3;
    case 'M':           return 1e6;
    case 'm':           return 1e-3;
    case 'G':           return 1e9;
    default:            return 1.0; // 'p' and anything else: _MULTIPLIER_MAP.get(c, 1)
    }
}

double siPrefix( char c )
{
    switch( c )
    {
    case 'p': return 1e-12;
    case 'n': return 1e-9;
    case 'u': return 1e-6;
    case 'm': return 1e-3;
    case 'k': case 'K': return 1e3;
    case 'M': return 1e6;
    case 'G': return 1e9;
    default:  return 1.0;
    }
}
} // namespace


std::optional<double> ParseFloat( const std::string& aStr )
{
    if( aStr.empty() )
        return std::nullopt;

    // Reject hex floats and anything strtod accepts that Python's float() does not.
    for( char c : aStr )
    {
        if( c == 'x' || c == 'X' || c == 'p' || c == 'P' )
            return std::nullopt;
    }

    char*  end = nullptr;
    double v = std::strtod( aStr.c_str(), &end );

    if( end == aStr.c_str() || *end != '\0' )
        return std::nullopt;

    return v;
}


std::optional<double> ParseResistorValue( std::string_view aValue )
{
    std::string s = normalizeUnicode( PP_TEXT::Strip( aValue ) );
    s = stripOhmChars( s );

    // re.split(r'[%W/±]', s)[0].strip()
    size_t cut = std::string::npos;

    for( size_t i = 0; i < s.size(); ++i )
    {
        if( s[i] == '%' || s[i] == 'W' || s[i] == '/' )
        {
            cut = i;
            break;
        }

        if( static_cast<unsigned char>( s[i] ) == 0xC2 && i + 1 < s.size()
            && static_cast<unsigned char>( s[i + 1] ) == 0xB1 )
        {
            cut = i;
            break;
        }
    }

    if( cut != std::string::npos )
        s = s.substr( 0, cut );

    s = PP_TEXT::Strip( s );

    if( s.empty() )
        return std::nullopt;

    // ^(\d+)([RKkMG])(\d+)$  e.g. 4k7
    {
        size_t i = 0;

        while( i < s.size() && isDigit( s[i] ) )
            ++i;

        if( i > 0 && i < s.size() && std::string( "RKkMG" ).find( s[i] ) != std::string::npos )
        {
            size_t j = i + 1;
            size_t k = j;

            while( k < s.size() && isDigit( s[k] ) )
                ++k;

            if( k > j && k == s.size() )
            {
                double whole = std::strtod( s.substr( 0, i ).c_str(), nullptr );
                double frac = std::strtod( s.substr( j, k - j ).c_str(), nullptr );
                return ( whole + frac / std::pow( 10.0, static_cast<double>( k - j ) ) )
                       * resistorMultiplier( s[i] );
            }
        }
    }

    // ^[Rr](\d+)$  e.g. R47
    if( ( s[0] == 'R' || s[0] == 'r' ) && s.size() > 1
        && std::all_of( s.begin() + 1, s.end(), isDigit ) )
    {
        double v = std::strtod( s.substr( 1 ).c_str(), nullptr );
        return v / std::pow( 10.0, static_cast<double>( s.size() - 1 ) );
    }

    // ^(\d+\.?\d*)([RKkMGp]?)$
    {
        size_t i = 0;

        while( i < s.size() && isDigit( s[i] ) )
            ++i;

        if( i > 0 )
        {
            if( i < s.size() && s[i] == '.' )
                ++i;

            while( i < s.size() && isDigit( s[i] ) )
                ++i;

            std::string num = s.substr( 0, i );

            if( i == s.size() )
                return std::strtod( num.c_str(), nullptr );

            if( i + 1 == s.size() && std::string( "RKkMGp" ).find( s[i] ) != std::string::npos )
                return std::strtod( num.c_str(), nullptr ) * resistorMultiplier( s[i] );
        }
    }

    return ParseFloat( s );
}


std::optional<double> ParseCapacitorValue( std::string_view aValue )
{
    std::string s = normalizeUnicode( PP_TEXT::Strip( aValue ) );
    s = PP_TEXT::ReplaceAll( s, "F", "" );
    s = PP_TEXT::ReplaceAll( s, "f", "" );

    std::vector<std::string> tokens = PP_TEXT::SplitWs( s );
    s = tokens.empty() ? std::string() : tokens.front();
    s = stripOhmChars( s );

    if( s.empty() )
        return std::nullopt;

    // ^(\d+\.?\d*)([pnuµμmkKMG]?)$
    {
        size_t i = 0;

        while( i < s.size() && isDigit( s[i] ) )
            ++i;

        if( i > 0 )
        {
            if( i < s.size() && s[i] == '.' )
                ++i;

            while( i < s.size() && isDigit( s[i] ) )
                ++i;

            std::string num = s.substr( 0, i );

            if( i == s.size() )
                return std::strtod( num.c_str(), nullptr );

            if( i + 1 == s.size() && std::string( "pnumkKMG" ).find( s[i] ) != std::string::npos )
                return std::strtod( num.c_str(), nullptr ) * siPrefix( s[i] );
        }
    }

    return ParseFloat( s );
}


std::string GetValueBucket( std::string_view aValue, std::string_view aFamily )
{
    if( aFamily == "resistor" )
    {
        if( auto ohms = ParseResistorValue( aValue ) )
        {
            double v = *ohms;

            if( v < 100 )      return "<100";
            if( v < 1000 )     return "100-1k";
            if( v < 5000 )     return "1k-4.7k";
            if( v < 15000 )    return "4.7k-10k";
            if( v < 100000 )   return "10k-100k";
            if( v < 1000000 )  return "100k-1M";
            return ">1M";
        }
    }
    else if( aFamily == "capacitor" )
    {
        if( auto farads = ParseCapacitorValue( aValue ) )
        {
            double v = *farads;

            if( v < 100e-12 ) return "<100pF";
            if( v < 1e-9 )    return "100pF-1nF";
            if( v < 100e-9 )  return "1nF-100nF";
            if( v < 1e-6 )    return "100nF-1\xC2\xB5" "F";
            if( v < 10e-6 )   return "1\xC2\xB5" "F-10\xC2\xB5" "F";
            if( v < 100e-6 )  return "10\xC2\xB5" "F-100\xC2\xB5" "F";
            return ">100\xC2\xB5" "F";
        }
    }

    return "unknown";
}


std::string DetectFamily( std::string_view aRef, std::string_view aLibId, std::string_view aValue,
                          std::string_view aKeywords )
{
    (void) aValue;

    // Reference prefixes, longest first; ties keep the dictionary order of the Python source.
    static const std::vector<std::pair<std::string, std::string>> refPrefixes = {
        { "LED", "led" },        { "FID", "fiducial" },   { "FB", "ferrite" },     { "SW", "switch" },
        { "BT", "battery" },     { "FL", "filter" },      { "TP", "test_point" },  { "MH", "mounting_hole" },
        { "R", "resistor" },     { "C", "capacitor" },    { "L", "inductor" },     { "D", "diode" },
        { "Q", "transistor" },   { "U", "ic" },           { "J", "connector" },    { "P", "connector" },
        { "Y", "crystal" },      { "F", "fuse" },         { "H", "mounting_hole" },{ "K", "relay" },
        { "T", "transformer" }
    };

    std::string refUpper = PP_TEXT::Upper( aRef );

    for( const auto& [prefix, family] : refPrefixes )
    {
        if( PP_TEXT::StartsWith( refUpper, prefix ) )
            return family;
    }

    // lib_id prefixes in the dictionary order of the Python source (first match wins).
    static const std::vector<std::pair<std::string, std::string>> libPrefixes = {
        { "Device:R", "resistor" },       { "Device:C", "capacitor" },   { "Device:L", "inductor" },
        { "Device:D", "diode" },          { "Device:LED", "led" },       { "Device:Q_", "transistor" },
        { "Device:Crystal", "crystal" },  { "Device:Fuse", "fuse" },     { "Device:Ferrite", "ferrite" },
        { "Connector", "connector" },     { "Switch", "switch" },        { "Regulator_Linear", "ic" },
        { "Regulator_Switching", "ic" },  { "MCU_", "ic" },              { "RF_Module", "ic" },
        { "Sensor_", "sensor" },          { "Amplifier_", "ic" },        { "Interface_", "ic" },
        { "Timer_", "ic" },               { "Memory_", "ic" },           { "Logic_", "ic" }
    };

    for( const auto& [prefix, family] : libPrefixes )
    {
        if( PP_TEXT::StartsWith( aLibId, prefix ) )
            return family;
    }

    static const std::vector<std::pair<std::string, std::string>> keywords = {
        { "resistor", "resistor" },   { "capacitor", "capacitor" }, { "inductor", "inductor" },
        { "ferrite", "ferrite" },     { "diode", "diode" },         { "led", "led" },
        { "tvs", "tvs_esd" },         { "esd", "tvs_esd" },         { "transistor", "transistor" },
        { "mosfet", "transistor" },   { "crystal", "crystal" },     { "oscillator", "crystal" },
        { "switch", "switch" },       { "button", "switch" },       { "connector", "connector" },
        { "header", "connector" },    { "sensor", "sensor" }
    };

    std::string kwLower = PP_TEXT::Lower( aKeywords );

    for( const auto& [kw, family] : keywords )
    {
        if( PP_TEXT::Contains( kwLower, kw ) )
            return family;
    }

    return "other";
}


bool IsStoplist( std::string_view aRef, std::string_view aFamily, std::string_view aValue,
                 std::string_view aKeywords )
{
    if( aFamily == "test_point" || aFamily == "mounting_hole" || aFamily == "fiducial" )
        return true;

    std::string refUpper = PP_TEXT::Upper( aRef );

    for( const char* prefix : { "TP", "MH", "FID", "H" } )
    {
        if( PP_TEXT::StartsWith( refUpper, prefix ) && !PP_TEXT::StartsWith( refUpper, "HE" ) )
            return true;
    }

    std::string haystack = PP_TEXT::Lower( std::string( aValue ) + " " + std::string( aKeywords ) );

    for( const char* kw : { "net-tie", "logo", "graphic", "power_flag", "pwr_flag" } )
    {
        if( PP_TEXT::Contains( haystack, kw ) )
            return true;
    }

    return false;
}


std::string NormalizePartKey( std::string_view aLibId, std::string_view aValue )
{
    std::string key = PP_TEXT::Strip( aValue );

    for( const char* suffix : { "-TR", "-TD", "T&R", "-ND", "-CT" } )
        key = PP_TEXT::ReplaceAll( key, suffix, "" );

    // re.sub(r'\s*[\(/].*$', '', key): cut at the first '(' or '/', dropping whitespace before it.
    size_t cut = key.find_first_of( "(/" );

    if( cut != std::string::npos )
    {
        key = key.substr( 0, cut );

        while( !key.empty() && ( key.back() == ' ' || key.back() == '\t' || key.back() == '\n'
                                 || key.back() == '\r' || key.back() == '\f' || key.back() == '\v' ) )
        {
            key.pop_back();
        }
    }

    // re.sub(r'[-_\s]+', '-', key)
    std::string collapsed;
    bool        inRun = false;

    for( char c : key )
    {
        bool sep = c == '-' || c == '_' || c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f'
                   || c == '\v';

        if( sep )
        {
            if( !inRun )
                collapsed.push_back( '-' );

            inRun = true;
        }
        else
        {
            collapsed.push_back( c );
            inRun = false;
        }
    }

    key = PP_TEXT::UpperUtf8( collapsed );

    if( key.empty() )
    {
        std::string lib( aLibId );
        size_t      colon = lib.rfind( ':' );
        key = PP_TEXT::UpperUtf8( colon == std::string::npos ? lib : lib.substr( colon + 1 ) );
    }

    return key;
}
} // namespace PP_NORMALIZE
