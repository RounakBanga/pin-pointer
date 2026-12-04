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

#include "pp_text.h"

#include <cstdint>

namespace PP_TEXT
{
static bool isSpace( unsigned char c )
{
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v';
}

std::string Lower( std::string_view aStr )
{
    std::string out( aStr );

    for( char& c : out )
    {
        if( c >= 'A' && c <= 'Z' )
            c = static_cast<char>( c + 32 );
    }

    return out;
}

std::string Upper( std::string_view aStr )
{
    std::string out( aStr );

    for( char& c : out )
    {
        if( c >= 'a' && c <= 'z' )
            c = static_cast<char>( c - 32 );
    }

    return out;
}

namespace
{
/// Simple (1:1) upper-case mapping for the scripts that occur in component values.
uint32_t upperCodepoint( uint32_t c, std::string* aMulti )
{
    if( c < 0x80 )
        return ( c >= 'a' && c <= 'z' ) ? c - 32 : c;

    if( c == 0xB5 )
        return 0x39C;                                            // micro sign -> Greek capital mu

    if( c == 0xDF )
    {
        *aMulti = "SS";                                          // sharp s
        return 0;
    }

    if( c >= 0xE0 && c <= 0xFE && c != 0xF7 )
        return c - 0x20;

    if( c == 0xFF )
        return 0x178;

    if( c == 0x131 )
        return 'I';                                              // dotless i

    if( c == 0x17F )
        return 'S';                                              // long s

    if( ( c >= 0x100 && c <= 0x137 ) || ( c >= 0x14A && c <= 0x177 ) )
        return ( c & 1 ) ? c - 1 : c;                            // pairs: even = upper, odd = lower

    if( ( c >= 0x139 && c <= 0x148 ) || ( c >= 0x179 && c <= 0x17E ) )
        return ( c & 1 ) ? c : c - 1;                            // pairs: odd = upper, even = lower

    if( c >= 0x3B1 && c <= 0x3C9 )
        return c == 0x3C2 ? 0x3A3 : c - 0x20;                    // Greek (final sigma -> capital sigma)

    if( c == 0x3AC )
        return 0x386;

    if( c >= 0x3AD && c <= 0x3AF )
        return c - 0x25;

    if( c == 0x3CC )
        return 0x38C;

    if( c == 0x3CD || c == 0x3CE )
        return c - 0x3F;

    if( c == 0x3CA || c == 0x3CB )
        return c - 0x20;

    if( c >= 0x430 && c <= 0x44F )
        return c - 0x20;                                         // Cyrillic

    if( c >= 0x450 && c <= 0x45F )
        return c - 0x50;

    return c;
}

void appendUtf8( std::string& aOut, uint32_t c )
{
    if( c < 0x80 )
    {
        aOut.push_back( static_cast<char>( c ) );
    }
    else if( c < 0x800 )
    {
        aOut.push_back( static_cast<char>( 0xC0 | ( c >> 6 ) ) );
        aOut.push_back( static_cast<char>( 0x80 | ( c & 0x3F ) ) );
    }
    else if( c < 0x10000 )
    {
        aOut.push_back( static_cast<char>( 0xE0 | ( c >> 12 ) ) );
        aOut.push_back( static_cast<char>( 0x80 | ( ( c >> 6 ) & 0x3F ) ) );
        aOut.push_back( static_cast<char>( 0x80 | ( c & 0x3F ) ) );
    }
    else
    {
        aOut.push_back( static_cast<char>( 0xF0 | ( c >> 18 ) ) );
        aOut.push_back( static_cast<char>( 0x80 | ( ( c >> 12 ) & 0x3F ) ) );
        aOut.push_back( static_cast<char>( 0x80 | ( ( c >> 6 ) & 0x3F ) ) );
        aOut.push_back( static_cast<char>( 0x80 | ( c & 0x3F ) ) );
    }
}
} // namespace


std::string UpperUtf8( std::string_view aStr )
{
    std::string out;
    out.reserve( aStr.size() );

    for( size_t i = 0; i < aStr.size(); )
    {
        unsigned char b = static_cast<unsigned char>( aStr[i] );
        uint32_t      cp;
        size_t        len;

        if( b < 0x80 )                       { cp = b; len = 1; }
        else if( ( b >> 5 ) == 0x6 && i + 1 < aStr.size() )
        {
            cp = ( ( b & 0x1F ) << 6 ) | ( static_cast<unsigned char>( aStr[i + 1] ) & 0x3F );
            len = 2;
        }
        else if( ( b >> 4 ) == 0xE && i + 2 < aStr.size() )
        {
            cp = ( ( b & 0x0F ) << 12 ) | ( ( static_cast<unsigned char>( aStr[i + 1] ) & 0x3F ) << 6 )
                 | ( static_cast<unsigned char>( aStr[i + 2] ) & 0x3F );
            len = 3;
        }
        else if( ( b >> 3 ) == 0x1E && i + 3 < aStr.size() )
        {
            cp = ( ( b & 0x07 ) << 18 ) | ( ( static_cast<unsigned char>( aStr[i + 1] ) & 0x3F ) << 12 )
                 | ( ( static_cast<unsigned char>( aStr[i + 2] ) & 0x3F ) << 6 )
                 | ( static_cast<unsigned char>( aStr[i + 3] ) & 0x3F );
            len = 4;
        }
        else
        {
            out.push_back( aStr[i] );        // invalid byte: pass through
            ++i;
            continue;
        }

        std::string multi;
        uint32_t    up = upperCodepoint( cp, &multi );

        if( !multi.empty() )
            out += multi;
        else
            appendUtf8( out, up );

        i += len;
    }

    return out;
}


std::string Strip( std::string_view aStr )
{
    size_t b = 0;
    size_t e = aStr.size();

    while( b < e && isSpace( aStr[b] ) )
        ++b;

    while( e > b && isSpace( aStr[e - 1] ) )
        --e;

    return std::string( aStr.substr( b, e - b ) );
}

bool StartsWith( std::string_view aStr, std::string_view aPrefix )
{
    return aStr.size() >= aPrefix.size() && aStr.substr( 0, aPrefix.size() ) == aPrefix;
}

bool Contains( std::string_view aStr, std::string_view aNeedle )
{
    return aStr.find( aNeedle ) != std::string_view::npos;
}

std::string ReplaceAll( std::string aStr, std::string_view aFrom, std::string_view aTo )
{
    if( aFrom.empty() )
        return aStr;

    size_t pos = 0;

    while( ( pos = aStr.find( aFrom, pos ) ) != std::string::npos )
    {
        aStr.replace( pos, aFrom.size(), aTo );
        pos += aTo.size();
    }

    return aStr;
}

std::vector<std::string> Split( std::string_view aStr, char aSep )
{
    std::vector<std::string> out;
    size_t                   start = 0;

    for( size_t i = 0; i <= aStr.size(); ++i )
    {
        if( i == aStr.size() || aStr[i] == aSep )
        {
            out.emplace_back( aStr.substr( start, i - start ) );
            start = i + 1;
        }
    }

    return out;
}

std::vector<std::string> SplitWs( std::string_view aStr )
{
    std::vector<std::string> out;
    size_t                   i = 0;

    while( i < aStr.size() )
    {
        while( i < aStr.size() && isSpace( aStr[i] ) )
            ++i;

        size_t j = i;

        while( j < aStr.size() && !isSpace( aStr[j] ) )
            ++j;

        if( j > i )
            out.emplace_back( aStr.substr( i, j - i ) );

        i = j;
    }

    return out;
}
} // namespace PP_TEXT
