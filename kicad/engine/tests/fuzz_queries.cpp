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

/*
 * Robustness fuzzer: takes real queries (corpus fixtures) and mutates them in ways a live schematic can produce
 * (missing data, odd characters, huge lists, unknown chips and pins).  The engine must neither crash nor return
 * non-finite scores nor more than three suggestions.  Meant to be run under AddressSanitizer + UBSan.
 *
 *   pp_fuzz_queries <model.json> <seed> <mutations-per-query> <fixture.ndjson>...
 */

#include "pp_engine.h"

#include <nlohmann/json.hpp>

#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <random>

using json = nlohmann::json;

static PP_QUERY queryFrom( const json& q )
{
    PP_QUERY out;
    out.chipRef = q["chip_ref"];
    out.chipKey = q["chip_key"];
    out.chipFamily = q["chip_family"];
    out.pinKey = q["pin_key"];
    out.fileName = q.value( "file_name", "" );

    for( const json& f : q["pin_functions"] )
        out.pinFunctions.push_back( f );

    for( const json& a : q["net_attachments"] )
        out.netAttachments.push_back( { a["label"], a["role"], a["family"] } );

    for( const json& p : q["board_parts"] )
        out.boardParts.push_back( { p["family"], p["value"], p["lib_id"] } );

    if( q.contains( "chip_parts" ) )
    {
        for( const json& cp : q["chip_parts"] )
        {
            PP_CHIP_PART part;
            part.label = cp["label"];

            for( const json& x : cp["pins"] )
                part.pins.push_back( x );

            for( const json& x : cp["funcs"] )
                part.funcs.push_back( x );

            out.chipParts.push_back( std::move( part ) );
        }
    }

    for( const json& h : q["hints"] )
        out.hints.push_back( { h.value( "kind", "" ), h.value( "text", "" ) } );

    for( auto it = q["attachments_by_pin"].begin(); it != q["attachments_by_pin"].end(); ++it )
    {
        std::vector<std::string> labels;

        for( const json& l : it.value() )
            labels.push_back( l );

        out.attachmentsByPin.emplace_back( it.key(), labels );
    }

    return out;
}


static std::string junk( std::mt19937_64& aRng )
{
    static const char* samples[] = { "",          ":",         "::::",       "resistor",  "resistor:",
                                     ":pullup",   "\xc2\xb5F", "\xff\xfe\xfd", "a b c",     "%s%s%n",
                                     "\xe2\x82\xac", "~",       "Net-(U1-1)", "1000000k", "-5",
                                     "0.0.0",     "\t\n",      "<MASKED>",   "100nF-1\xc2\xb5F" };
    std::string s = samples[aRng() % ( sizeof( samples ) / sizeof( samples[0] ) )];

    if( aRng() % 17 == 0 )
        s = std::string( 5000 + aRng() % 5000, 'x' );

    return s;
}


static std::string g_trace;   ///< mutation numbers applied to the current query (printed when PP_FUZZ_TRACE is set)


static void mutate( PP_QUERY& q, std::mt19937_64& aRng )
{
    const unsigned which = static_cast<unsigned>( aRng() % 17 );
    g_trace += std::to_string( which ) + " ";

    switch( which )
    {
    case 0: q.pinFunctions.clear(); break;
    case 1: q.chipKey = junk( aRng ); break;
    case 2: q.pinKey = junk( aRng ); break;
    case 3: q.netAttachments.clear(); break;
    case 4: q.boardParts.clear(); break;
    case 5:
        if( !q.boardParts.empty() )
            for( int i = 0; i < 2000; ++i )
                q.boardParts.push_back( q.boardParts[i % q.boardParts.size()] );
        break;
    case 6:
        for( int i = 0; i < 300; ++i )
            q.netAttachments.push_back( { junk( aRng ), junk( aRng ), junk( aRng ) } );
        break;
    case 7:
        for( auto& a : q.netAttachments )
            a.label = junk( aRng );
        break;
    case 8:
        for( auto& p : q.boardParts )
        {
            p.family = junk( aRng );
            p.value = junk( aRng );
            p.libId = junk( aRng );
        }
        break;
    case 9: q.hints.push_back( { junk( aRng ), junk( aRng ) } ); break;
    case 10: q.attachmentsByPin.clear(); break;
    case 11: q.attachmentsByPin.emplace_back( junk( aRng ), std::vector<std::string>{ junk( aRng ), junk( aRng ) } ); break;
    case 12: q.chipFamily = junk( aRng ); break;
    case 14: q.chipParts.clear(); break;
    case 15:
        for( int i = 0; i < 300; ++i )
            q.chipParts.push_back( { junk( aRng ), { junk( aRng ), junk( aRng ) }, { junk( aRng ) } } );
        break;
    case 16:
        for( auto& p : q.chipParts )
        {
            p.label = junk( aRng );
            p.pins.clear();
        }
        break;
    default: q.fileName = junk( aRng ); break;
    }
}


int main( int argc, char** argv )
{
    if( argc < 5 )
    {
        std::cerr << "usage: pp_fuzz_queries <model.json> <seed> <mutations-per-query> <fixture.ndjson>...\n";
        return 2;
    }

    std::string err;
    auto        model = PP_MODEL::LoadFile( argv[1], &err );

    if( !model )
    {
        std::cerr << "model load failed: " << err << "\n";
        return 2;
    }

    PP_ENGINE        engine( *model );
    std::mt19937_64  rng( std::stoull( argv[2] ) );
    const int        perQuery = std::stoi( argv[3] );
    long             runs = 0, bad = 0, exceptions = 0;
    const bool       traceOn = std::getenv( "PP_FUZZ_TRACE" ) != nullptr;

    for( int a = 4; a < argc; ++a )
    {
        std::ifstream in( argv[a] );
        std::string   line;
        long          n = 0;

        while( std::getline( in, line ) )
        {
            if( ++n % 25 )   // every 25th query: the fixtures are large, the mutations are many
                continue;

            PP_QUERY base = queryFrom( json::parse( line )["query"] );

            for( int m = 0; m < perQuery; ++m )
            {
                PP_QUERY q = base;
                g_trace.clear();
                int      steps = 1 + static_cast<int>( rng() % 3 );

                for( int s = 0; s < steps; ++s )
                    mutate( q, rng );

                ++runs;

                if( traceOn )
                    std::cerr << "run " << runs << " " << argv[a] << ":" << n << " mutations " << g_trace << std::endl;

                try
                {
                    PP_RESULT r = engine.Suggest( q );
                    bool      ok = r.top3.size() <= 3;

                    for( const auto& s : r.top3 )
                    {
                        const double score = s.cand.hasRerank ? s.cand.rerankScore : s.cand.pSeen;
                        ok = ok && std::isfinite( score ) && std::isfinite( s.cand.pSeen ) && !s.cand.label.empty();
                    }

                    if( !ok )
                    {
                        ++bad;

                        if( bad <= 10 )
                            std::cerr << "bad result for mutated query of " << argv[a] << ":" << n << "\n";
                    }
                }
                catch( const std::exception& ex )
                {
                    ++exceptions;

                    if( exceptions <= 10 )
                        std::cerr << "exception " << ex.what() << " at " << argv[a] << ":" << n << "\n";
                }
            }
        }
    }

    std::cout << "FUZZ " << runs << " mutated queries, " << bad << " bad results, " << exceptions << " exceptions\n";
    return ( bad || exceptions ) ? 1 : 0;
}
