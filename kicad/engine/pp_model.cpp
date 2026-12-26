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

#include "pp_model.h"

#include <nlohmann/json.hpp>

#include <fstream>
#include <sstream>

using json = nlohmann::json;

namespace
{
std::vector<std::string> strList( const json& aJ )
{
    std::vector<std::string> out;

    if( aJ.is_array() )
    {
        for( const json& e : aJ )
            out.push_back( e.get<std::string>() );
    }

    return out;
}

std::vector<double> numList( const json& aJ )
{
    std::vector<double> out;

    for( const json& e : aJ )
        out.push_back( e.get<double>() );

    return out;
}
} // namespace


std::unique_ptr<PP_MODEL> PP_MODEL::LoadFile( const std::string& aPath, std::string* aError )
{
    std::ifstream in( aPath, std::ios::binary );

    if( !in )
    {
        if( aError )
            *aError = "cannot open " + aPath;

        return nullptr;
    }

    std::stringstream ss;
    ss << in.rdbuf();
    return LoadString( ss.str(), aError );
}


std::unique_ptr<PP_MODEL> PP_MODEL::LoadString( const std::string& aJson, std::string* aError )
{
    auto fail = [&]( const std::string& aMsg ) -> std::unique_ptr<PP_MODEL>
    {
        if( aError )
            *aError = aMsg;

        return nullptr;
    };

    json j = json::parse( aJson, nullptr, false );

    if( j.is_discarded() || !j.is_object() )
        return fail( "model is not valid JSON" );

    if( j.value( "format", "" ) != "pinpointer-model" )
        return fail( "not a pinpointer model file" );

    if( j.value( "version", 0 ) != FORMAT_VERSION )
        return fail( "unsupported model version " + std::to_string( j.value( "version", 0 ) ) );

    auto model = std::make_unique<PP_MODEL>();
    model->name = j.value( "name", "" );

    // Anchors
    for( const json& c : j["anchors"]["chips"] )
    {
        PP_ANCHORS::CHIP chip;
        chip.key = c.value( "key", "" );
        chip.family = c.value( "family", "" );
        chip.aliases = strList( c.value( "aliases", json::array() ) );

        for( auto it = c["pin_map"].begin(); it != c["pin_map"].end(); ++it )
            chip.pinMap[it.key()] = it.value().get<std::string>();

        for( auto it = c["pin_functions"].begin(); it != c["pin_functions"].end(); ++it )
            chip.pinFunctions[it.key()] = strList( it.value() );

        model->anchors.AddChip( std::move( chip ) );
    }

    model->anchors.Finalize();

    // Rules
    for( const json& r : j["rules"] )
    {
        PP_RULES::CHIP_RULES rules;

        for( const json& c : r.value( "constraints", json::array() ) )
            rules.constraints.push_back( { c.value( "pin", "" ), c.value( "type", "" ), c.value( "description", "" ),
                                           c.value( "pin_aliases", std::vector<std::string>() ) } );

        for( const json& e : r.value( "expected_attachments", json::array() ) )
        {
            PP_RULES::EXPECTED exp;
            exp.pin = e.value( "pin", "" );
            exp.attachment = e.value( "attachment", "" );
            exp.description = e.value( "description", "" );
            exp.severity = e.value( "severity", "warning" );

            if( e.contains( "prevalence_expected" ) && e["prevalence_expected"].is_number() )
                exp.prevalenceExpected = e["prevalence_expected"].get<double>();

            exp.aliases = e.value( "pin_aliases", std::vector<std::string>() );
            rules.expected.push_back( std::move( exp ) );
        }

        rules.essentialsSource = r.value( "essentials_source", "" );

        for( const json& e : r.value( "essentials", json::array() ) )
        {
            rules.essentials.push_back( { e.value( "pins", std::vector<std::string>() ), e.value( "label", "" ),
                                          e.value( "value", "" ), e.value( "rail", "" ), e.value( "per_pin", false ),
                                          e.value( "power", "" ), e.value( "why", "" ) } );
        }

        model->rules.SetChip( r.value( "chip_key", "" ), std::move( rules ) );
    }

    // Filters
    const json& filters = j.value( "filters", json::object() );

    for( const std::string& s : strList( filters.value( "suppress_labels", json::array() ) ) )
        model->suppressLabels.insert( s );

    for( const std::string& s : strList( filters.value( "connector_friendly_functions", json::array() ) ) )
        model->connectorFriendlyFunctions.insert( s );

    model->maxPerFamilyRole = filters.value( "max_per_family_role", 1 );

    // Stage 1
    const json& s1 = j["stage1"];
    model->stage1.SetParams( s1.value( "shortlist_size", 20 ), s1.value( "n_min", 20 ), s1.value( "n_abstain", 30 ) );

    static const char* levelNames[4] = { "chip_pin", "chip_func", "family_func", "func" };

    for( int level = 0; level < 4; ++level )
    {
        for( const json& row : s1["tables"][levelNames[level]] )
        {
            // [key..., counts, denom] ; level 3 has one key part, the others two
            size_t       nkey = level == 3 ? 1 : 2;
            std::string  key = level == 3 ? row[0].get<std::string>()
                                          : PP_STAGE1::Key( row[0].get<std::string>(), row[1].get<std::string>() );
            PP_STAGE1::TABLE table;

            for( const json& lc : row[nkey] )
                table.counts.push_back( { lc[0].get<std::string>(), lc[1].get<int>() } );

            table.denom = row[nkey + 1].get<int>();
            model->stage1.AddTable( level, key, std::move( table ) );
        }
    }

    // Stage 2
    const json& s2 = j.value( "stage2", json::object() );
    model->featureNames = strList( s2.value( "feature_names", json::array() ) );

    if( s2.contains( "context" ) )
    {
        model->contextVocab = strList( s2["context"].value( "vocab", json::array() ) );
        model->contextMinParts = s2["context"].value( "min_parts", 0 );
    }

    if( s2.contains( "lightgbm" ) && s2["lightgbm"].is_string() )
    {
        if( auto err = model->booster.Parse( s2["lightgbm"].get<std::string>() ) )
            return fail( "stage 2: " + *err );

        model->hasBooster = true;
    }

    // Name hints (optional)
    const json& hints = j.value( "hints", json::object() );
    model->hintsKind = hints.value( "kind", "none" );
    model->hintsDim = hints.value( "dim", 0 );

    if( model->hintsKind != "none" )
    {
        for( auto it = hints["profiles"].begin(); it != hints["profiles"].end(); ++it )
            model->hintProfiles[it.key()] = numList( it.value() );

        for( auto it = hints["descs"].begin(); it != hints["descs"].end(); ++it )
            model->hintDescriptions[it.key()] = numList( it.value() );
    }

    return model;
}
