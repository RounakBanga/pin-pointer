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

#include "pp_hints.h"
#include "pp_text.h"

#include <cmath>
#include <cstdint>
#include <set>

namespace PP_HINTS
{
namespace
{
uint32_t fnv1a( const unsigned char* aData, size_t aLen )
{
    uint32_t h = 2166136261u;

    for( size_t i = 0; i < aLen; ++i )
    {
        h ^= aData[i];
        h *= 16777619u;
    }

    return h;
}
} // namespace


std::string HintsToText( const std::vector<PP_HINT>& aHints )
{
    std::vector<std::string> parts;

    for( const PP_HINT& h : aHints )
    {
        std::string t = PP_TEXT::Strip( h.text );

        if( t.empty() || PP_TEXT::StartsWith( t, "Net-(" ) || PP_TEXT::StartsWith( t, "unconnected-(" ) )
            continue;

        t = PP_TEXT::ReplaceAll( t, ".kicad_sch", "" );
        t = PP_TEXT::ReplaceAll( t, "_", " " );
        t = PP_TEXT::ReplaceAll( t, "-", " " );
        parts.push_back( t );
    }

    std::set<std::string>    seen;
    std::vector<std::string> uniq;

    for( const std::string& p : parts )
    {
        if( seen.insert( PP_TEXT::Lower( p ) ).second )
            uniq.push_back( p );
    }

    std::string out;

    for( size_t i = 0; i < uniq.size() && i < 20; ++i )
    {
        if( i )
            out += " | ";

        out += uniq[i];
    }

    return out;
}


std::vector<double> Embed( std::string_view aText, int aDim )
{
    std::vector<double> vec( static_cast<size_t>( aDim ), 0.0 );

    std::string raw( aText );

    for( char& c : raw )
    {
        if( c >= 'A' && c <= 'Z' )
            c = static_cast<char>( c + 32 );
    }

    auto isWordByte = []( unsigned char b ) { return ( b >= '0' && b <= '9' ) || ( b >= 'a' && b <= 'z' ) || b >= 128; };

    size_t i = 0;

    while( i < raw.size() )
    {
        while( i < raw.size() && !isWordByte( static_cast<unsigned char>( raw[i] ) ) )
            ++i;

        size_t j = i;

        while( j < raw.size() && isWordByte( static_cast<unsigned char>( raw[j] ) ) )
            ++j;

        if( j > i )
        {
            std::string s = " " + raw.substr( i, j - i ) + " ";

            for( size_t n = 3; n <= 5; ++n )
            {
                if( s.size() < n )
                    continue;

                for( size_t k = 0; k + n <= s.size(); ++k )
                {
                    uint32_t h = fnv1a( reinterpret_cast<const unsigned char*>( s.data() ) + k, n );
                    vec[h % static_cast<uint32_t>( aDim )] += ( h & 0x80000000u ) ? -1.0 : 1.0;
                }
            }
        }

        i = j;
    }

    double sq = 0.0;

    for( double v : vec )
        sq += v * v;

    double norm = std::sqrt( sq );

    if( norm > 0 )
    {
        for( double& v : vec )
            v /= norm;
    }

    return vec;
}


double Cosine( const std::vector<double>& aA, const std::vector<double>& aB )
{
    if( aA.size() != aB.size() || aA.empty() )
        return 0.0;

    double dot = 0.0, na = 0.0, nb = 0.0;

    for( size_t i = 0; i < aA.size(); ++i )
    {
        dot += aA[i] * aB[i];
        na += aA[i] * aA[i];
        nb += aB[i] * aB[i];
    }

    na = std::sqrt( na );
    nb = std::sqrt( nb );

    return ( na > 0 && nb > 0 ) ? dot / ( na * nb ) : 0.0;
}
} // namespace PP_HINTS
