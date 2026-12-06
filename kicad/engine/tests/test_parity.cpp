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
 * Parity tests: the native engine must reproduce the Python reference implementation (golden vectors
 * written by scripts/make_golden.py) for normalisation, anchors, Stage 1, the tree evaluator, feature
 * vectors and complete suggestion payloads.
 *
 *   pp_test_parity <model.json> <golden_dir>
 */

#include "pp_engine.h"
#include "pp_hints.h"
#include "pp_normalize.h"

#include <nlohmann/json.hpp>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <fstream>
#include <iostream>
#include <sstream>

using json = nlohmann::json;

static int g_checks = 0;
static int g_fail = 0;

#define CHECK( cond, ... )                                                                                  \
    do                                                                                                      \
    {                                                                                                       \
        ++g_checks;                                                                                         \
        if( !( cond ) )                                                                                     \
        {                                                                                                   \
            ++g_fail;                                                                                       \
            if( g_fail <= 25 )                                                                              \
                std::cerr << "FAIL " << __FILE__ << ":" << __LINE__ << "  " << #cond << "  " << __VA_ARGS__ \
                          << "\n";                                                                          \
        }                                                                                                   \
    } while( 0 )

static json loadJson( const std::string& aPath )
{
    std::ifstream in( aPath );

    if( !in )
    {
        std::cerr << "cannot open " << aPath << "\n";
        std::exit( 2 );
    }

    return json::parse( in );
}

static bool near( double a, double b, double tol )
{
    return std::fabs( a - b ) <= tol * std::max( 1.0, std::fabs( b ) );
}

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

int main( int argc, char** argv )
{
    if( argc < 3 )
    {
        std::cerr << "usage: pp_test_parity <model.json> <golden_dir>\n";
        return 2;
    }

    const std::string golden = argv[2];
    std::string       err;
    auto              model = PP_MODEL::LoadFile( argv[1], &err );

    if( !model )
    {
        std::cerr << "model load failed: " << err << "\n";
        return 2;
    }

    PP_ENGINE engine( *model );

    // 1. normalisation
    {
        json g = loadJson( golden + "/normalize.json" );

        for( const json& c : g["bucket"] )
            CHECK( PP_NORMALIZE::GetValueBucket( c["value"].get<std::string>(), c["family"].get<std::string>() )
                           == c["bucket"].get<std::string>(),
                   "value='" << c["value"] << "' family=" << c["family"] );

        for( const json& c : g["part_key"] )
            CHECK( PP_NORMALIZE::NormalizePartKey( c["lib_id"].get<std::string>(), c["value"].get<std::string>() )
                           == c["key"].get<std::string>(),
                   "lib=" << c["lib_id"] << " value=" << c["value"] );

        for( const json& c : g["family"] )
        {
            std::string fam = PP_NORMALIZE::DetectFamily( c["ref"].get<std::string>(), c["lib_id"].get<std::string>(),
                                                          c["value"].get<std::string>(), c["keywords"].get<std::string>() );
            CHECK( fam == c["family"].get<std::string>(), "ref=" << c["ref"] << " lib=" << c["lib_id"] );
            CHECK( PP_NORMALIZE::IsStoplist( c["ref"].get<std::string>(), fam, c["value"].get<std::string>(),
                                             c["keywords"].get<std::string>() )
                           == c["stoplist"].get<bool>(),
                   "stoplist ref=" << c["ref"] );
        }

        std::cout << "normalize: " << g["bucket"].size() << " buckets, " << g["part_key"].size() << " part keys, "
                  << g["family"].size() << " families\n";
    }

    // 2. anchors
    {
        json g = loadJson( golden + "/anchors.json" );

        for( const json& c : g["resolve"] )
        {
            auto chip = model->anchors.ResolveChip( c["lib_id"].get<std::string>(), c["value"].get<std::string>(),
                                                    c["ref"].get<std::string>() );
            bool match = c["chip"].is_null() ? !chip.has_value() : ( chip && *chip == c["chip"].get<std::string>() );
            CHECK( match, "lib=" << c["lib_id"] << " value=" << c["value"] << " ref=" << c["ref"] );
        }

        for( const json& c : g["pins"] )
        {
            std::string chip = c["chip"];
            std::string pk = model->anchors.CanonicalizePin( chip, c["name"].get<std::string>(), c["number"].get<std::string>() );
            CHECK( pk == c["pin_key"].get<std::string>(), "chip=" << chip << " name=" << c["name"] );
            std::vector<std::string> funcs = model->anchors.GetPinFunctions( chip, pk );
            CHECK( funcs == c["functions"].get<std::vector<std::string>>(), "funcs chip=" << chip << " pin=" << pk );
            CHECK( model->anchors.GetFamily( chip ) == c["family"].get<std::string>(), "family " << chip );
        }

        std::cout << "anchors: " << g["resolve"].size() << " resolves, " << g["pins"].size() << " pins\n";
    }

    // 3. hashed name-hint embedding
    {
        json g = loadJson( golden + "/hashed.json" );

        for( const json& c : g["embed"] )
        {
            std::vector<double> v = PP_HINTS::Embed( c["text"].get<std::string>(), g["dim"].get<int>() );
            const json&         e = c["vec"];
            CHECK( v.size() == e.size(), "dim" );

            for( size_t i = 0; i < v.size() && i < e.size(); ++i )
                CHECK( near( v[i], e[i].get<double>(), 1e-12 ), "text='" << c["text"] << "' i=" << i );
        }

        for( const json& c : g["hints_to_text"] )
        {
            std::vector<PP_HINT> hints;

            for( const json& h : c["hints"] )
                hints.push_back( { h.value( "kind", "" ), h.value( "text", "" ) } );

            CHECK( PP_HINTS::HintsToText( hints ) == c["text"].get<std::string>(), "hints_to_text" );
        }

        std::cout << "hashed hints: " << g["embed"].size() << " embeddings\n";
    }

    // 4. tree evaluator
    {
        json g = loadJson( golden + "/booster.json" );
        double worst = 0;

        for( size_t i = 0; i < g["rows"].size(); ++i )
        {
            std::vector<float> row;

            for( const json& x : g["rows"][i] )
                row.push_back( static_cast<float>( x.get<double>() ) );

            double got = model->booster.Predict( row );
            double want = g["scores"][i].get<double>();
            worst = std::max( worst, std::fabs( got - want ) );
            CHECK( std::fabs( got - want ) < 1e-9, "row " << i << " got=" << got << " want=" << want );
        }

        std::cout << "booster: " << g["rows"].size() << " rows, " << model->booster.TreeCount()
                  << " trees, max |diff| = " << worst << "\n";
    }

    // 5. Stage 1
    {
        json g = loadJson( golden + "/stage1.json" );

        for( const json& c : g )
        {
            std::vector<std::string> funcs = c["functions"].get<std::vector<std::string>>();
            auto got = model->stage1.Predict( c["chip_key"], c["chip_family"], c["pin_key"], funcs );
            const json& want = c["expect"];
            CHECK( got.size() == want.size(), "size chip=" << c["chip_key"] << " pin=" << c["pin_key"] );

            for( size_t i = 0; i < got.size() && i < want.size(); ++i )
            {
                CHECK( got[i].label == want[i]["label"].get<std::string>(), "rank " << i << " " << got[i].label );
                CHECK( got[i].nSupport == want[i]["n_support"].get<int>(), "n" );
                CHECK( got[i].nDenominator == want[i]["n_denominator"].get<int>(), "denom" );
                CHECK( got[i].backoffLevel == want[i]["backoff_level"].get<int>(), "level" );
                CHECK( got[i].backoffName == want[i]["backoff_name"].get<std::string>(), "level name" );
                CHECK( got[i].rank == want[i]["rank"].get<int>(), "rank" );
                CHECK( near( got[i].pSeen, want[i]["p_seen"].get<double>(), 1e-12 ), "p_seen" );
            }
        }

        std::cout << "stage 1: " << g.size() << " shortlists\n";
    }

    json engineCases = loadJson( golden + "/engine.json" );

    // 6. feature vectors
    {
        json g = loadJson( golden + "/features.json" );
        CHECK( model->featureNames == g["feature_names"].get<std::vector<std::string>>(), "feature order" );

        for( const json& c : g["cases"] )
        {
            PP_QUERY     q = queryFrom( engineCases[c["case"].get<size_t>()]["query"] );
            PP_CANDIDATE cand;
            cand.label = c["cand"]["label"];
            cand.pSeen = c["cand"]["p_seen"];
            cand.nSupport = c["cand"]["n_support"];
            cand.backoffLevel = c["cand"]["backoff_level"];
            cand.rank = c["cand"]["rank"];
            cand.constraints.ok = c["cand"]["constraints_ok"];

            std::vector<float> got = engine.BuildFeatureVector( cand, q );
            const json&        want = c["vec"];
            CHECK( got.size() == want.size(), "feature count" );

            for( size_t i = 0; i < got.size() && i < want.size(); ++i )
                CHECK( near( got[i], want[i].get<double>(), 1e-6 ), "feature " << model->featureNames[i] << " label="
                                                                           << cand.label << " got=" << got[i]
                                                                           << " want=" << want[i] );
        }

        std::cout << "features: " << g["cases"].size() << " candidate vectors\n";
    }

    // 7. complete suggestion payloads
    {
        std::vector<double> micros;

        for( const json& c : engineCases )
        {
            PP_QUERY q = queryFrom( c["query"] );
            auto     t0 = std::chrono::steady_clock::now();
            PP_RESULT r = engine.Suggest( q );
            micros.push_back( std::chrono::duration<double, std::micro>( std::chrono::steady_clock::now() - t0 ).count() );

            const json& e = c["expect"];
            CHECK( r.abstain == e["abstain"].get<bool>(), "abstain pin=" << q.pinKey );
            CHECK( r.pin == e["pin"].get<std::string>(), "pin" );
            CHECK( r.top3.size() == e["top3"].size(), "top3 size chip=" << q.chipKey << " pin=" << q.pinKey );

            for( size_t i = 0; i < r.top3.size() && i < e["top3"].size(); ++i )
            {
                const json& w = e["top3"][i];
                const auto& s = r.top3[i];
                CHECK( s.cand.label == w["label"]["raw"].get<std::string>(),
                       "label rank " << i << " chip=" << q.chipKey << " pin=" << q.pinKey << " got=" << s.cand.label );
                CHECK( s.cand.nSupport == w["seen_in"]["n"].get<int>(), "n" );
                CHECK( s.cand.nDenominator == w["seen_in"]["denominator"].get<int>(), "denominator" );
                CHECK( s.cand.backoffName == w["seen_in"]["backoff_level"].get<std::string>(), "backoff" );
                CHECK( std::fabs( s.cand.pSeen - w["seen_in"]["fraction"].get<double>() ) < 6e-5, "fraction" );
                double score = s.cand.hasRerank ? s.cand.rerankScore : s.cand.pSeen;
                CHECK( std::fabs( score - w["score"].get<double>() ) < 6e-5, "score got=" << score << " want=" << w["score"] );
                CHECK( s.wiring == w["wiring"].get<std::string>(), "wiring" );
                CHECK( s.reasons.size() == w["reasons"].size(), "reasons size" );

                for( size_t k = 0; k < s.reasons.size() && k < w["reasons"].size(); ++k )
                {
                    CHECK( s.reasons[k].type == w["reasons"][k]["type"].get<std::string>(), "reason type" );
                    CHECK( s.reasons[k].text == w["reasons"][k]["text"].get<std::string>(),
                           "reason text got='" << s.reasons[k].text << "' want=" << w["reasons"][k]["text"] );
                }

                CHECK( s.cand.constraints.ok == w["constraints"]["ok"].get<bool>(), "constraints ok" );
            }

            CHECK( r.flags.size() == e["flags"].size(), "flags size chip=" << q.chipKey << " pin=" << q.pinKey
                                                                         << " got=" << r.flags.size()
                                                                         << " want=" << e["flags"].size() );

            for( size_t i = 0; i < r.flags.size() && i < e["flags"].size(); ++i )
            {
                const json& w = e["flags"][i];
                CHECK( r.flags[i].pin == w["pin"].get<std::string>(), "flag pin" );
                CHECK( r.flags[i].expected == w["expected"].get<std::string>(), "flag expected" );
                CHECK( r.flags[i].source == w["source"].get<std::string>(), "flag source" );
                CHECK( r.flags[i].severity == w["severity"].get<std::string>(), "flag severity" );
                CHECK( r.flags[i].description == w["description"].get<std::string>(),
                       "flag desc got='" << r.flags[i].description << "' want=" << w["description"] );
            }
        }

        std::sort( micros.begin(), micros.end() );
        double mean = 0;

        for( double m : micros )
            mean += m;

        mean /= micros.size();
        std::cout << "engine: " << engineCases.size() << " payloads; Suggest() mean " << mean << " us, p95 "
                  << micros[static_cast<size_t>( micros.size() * 0.95 )] << " us, max " << micros.back() << " us\n";
    }

    std::cout << ( g_fail ? "FAILED" : "OK" ) << ": " << g_checks << " checks, " << g_fail << " failures\n";
    return g_fail ? 1 : 0;
}
