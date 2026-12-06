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
 * Whole-corpus sweep: replays every query of NDJSON fixture files (scripts/make_corpus_sweep.py) through the native
 * engine and compares the complete payload with the Python reference.  Also fails on NaN/inf scores, empty labels
 * and exceptions.
 *
 *   pp_corpus_sweep <model.json> <fixture.ndjson>...
 */

#include "pp_engine.h"

#include <nlohmann/json.hpp>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <fstream>
#include <iostream>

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


/// Returns the first difference between the native result and the reference, or an empty string.
static std::string compare( const PP_RESULT& r, const json& e )
{
    if( r.abstain != e["abstain"].get<bool>() )
        return "abstain";

    if( r.pin != e["pin"].get<std::string>() )
        return "pin";

    if( r.top3.size() != e["top3"].size() )
        return "top3 size " + std::to_string( r.top3.size() ) + " vs " + std::to_string( e["top3"].size() );

    for( size_t i = 0; i < r.top3.size(); ++i )
    {
        const json& w = e["top3"][i];
        const auto& s = r.top3[i];
        std::string at = "rank " + std::to_string( i ) + " ";

        double score = s.cand.hasRerank ? s.cand.rerankScore : s.cand.pSeen;

        if( !std::isfinite( score ) || !std::isfinite( s.cand.pSeen ) )
            return at + "non-finite score";

        if( s.cand.label.empty() )
            return at + "empty label";

        if( s.cand.label != w["label"]["raw"].get<std::string>() )
            return at + "label " + s.cand.label + " vs " + w["label"]["raw"].get<std::string>();

        if( s.cand.nSupport != w["seen_in"]["n"].get<int>() || s.cand.nDenominator != w["seen_in"]["denominator"].get<int>() )
            return at + "evidence counts";

        if( s.cand.backoffName != w["seen_in"]["backoff_level"].get<std::string>() )
            return at + "backoff";

        if( std::fabs( s.cand.pSeen - w["seen_in"]["fraction"].get<double>() ) > 6e-5 )
            return at + "fraction";

        if( std::fabs( score - w["score"].get<double>() ) > 6e-5 )
            return at + "score";

        if( s.wiring != w["wiring"].get<std::string>() )
            return at + "wiring";

        if( s.reasons.size() != w["reasons"].size() )
            return at + "reasons size";

        for( size_t k = 0; k < s.reasons.size(); ++k )
        {
            if( s.reasons[k].type != w["reasons"][k]["type"].get<std::string>()
                || s.reasons[k].text != w["reasons"][k]["text"].get<std::string>() )
                return at + "reason " + std::to_string( k );
        }

        if( s.cand.constraints.ok != w["constraints"]["ok"].get<bool>() )
            return at + "constraints";
    }

    if( r.flags.size() != e["flags"].size() )
        return "flags size";

    for( size_t i = 0; i < r.flags.size(); ++i )
    {
        const json& w = e["flags"][i];

        if( r.flags[i].pin != w["pin"].get<std::string>() || r.flags[i].expected != w["expected"].get<std::string>()
            || r.flags[i].source != w["source"].get<std::string>()
            || r.flags[i].severity != w["severity"].get<std::string>()
            || r.flags[i].description != w["description"].get<std::string>() )
            return "flag " + std::to_string( i );
    }

    return "";
}


int main( int argc, char** argv )
{
    if( argc < 3 )
    {
        std::cerr << "usage: pp_corpus_sweep <model.json> <fixture.ndjson>...\n";
        return 2;
    }

    std::string err;
    auto        model = PP_MODEL::LoadFile( argv[1], &err );

    if( !model )
    {
        std::cerr << "model load failed: " << err << "\n";
        return 2;
    }

    PP_ENGINE engine( *model );
    long      total = 0, bad = 0, crashes = 0;
    std::vector<double> micros;
    std::map<std::string, long> byKind;

    for( int a = 2; a < argc; ++a )
    {
        std::ifstream in( argv[a] );
        std::string   line;
        long          n = 0, fileBad = 0;

        while( std::getline( in, line ) )
        {
            ++n;
            ++total;
            std::string diff;

            try
            {
                json     c = json::parse( line );
                PP_QUERY q = queryFrom( c["query"] );
                auto     t0 = std::chrono::steady_clock::now();
                PP_RESULT r = engine.Suggest( q );
                micros.push_back( std::chrono::duration<double, std::micro>( std::chrono::steady_clock::now() - t0 ).count() );
                diff = compare( r, c["expect"] );

                if( !diff.empty() && bad < 30 )
                    std::cerr << argv[a] << ":" << n << " " << c["query"]["chip_key"] << "/" << c["query"]["pin_key"] << "  " << diff << "\n";
            }
            catch( const std::exception& ex )
            {
                ++crashes;
                diff = std::string( "exception: " ) + ex.what();
                std::cerr << argv[a] << ":" << n << " " << diff << "\n";
            }

            if( !diff.empty() )
            {
                ++bad;
                ++fileBad;
                ++byKind[diff.substr( 0, diff.find( ' ', diff.find( ' ' ) == std::string::npos ? 0 : diff.find( ' ' ) + 1 ) )];
            }
        }

        std::cout << argv[a] << ": " << n << " queries, " << fileBad << " differ\n" << std::flush;
    }

    std::sort( micros.begin(), micros.end() );
    double mean = 0;

    for( double m : micros )
        mean += m;

    if( !micros.empty() )
        mean /= micros.size();

    std::cout << "TOTAL " << total << " queries, " << bad << " differ, " << crashes << " exceptions\n";

    for( const auto& [k, v] : byKind )
        std::cout << "  " << k << ": " << v << "\n";

    if( !micros.empty() )
        std::cout << "Suggest(): mean " << mean << " us, p50 " << micros[micros.size() / 2] << " us, p99 "
                  << micros[static_cast<size_t>( micros.size() * 0.99 )] << " us, max " << micros.back() << " us\n";

    return bad ? 1 : 0;
}
