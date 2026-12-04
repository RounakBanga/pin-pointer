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

#ifndef PP_BOOSTER_H
#define PP_BOOSTER_H

#include <optional>
#include <string>
#include <vector>

/**
 * Minimal gradient-boosted-tree evaluator for LightGBM text models (numerical splits only).
 *
 * Stage 2 of the engine is a LightGBM LambdaRank model; at inference the raw score is simply the sum of the
 * leaf values, so no external library is needed. Parity with lightgbm.Booster.predict is tested.
 */
class PP_BOOSTER
{
public:
    /// Parse the output of Booster.model_to_string(); returns an error string or std::nullopt on success.
    std::optional<std::string> Parse( const std::string& aModelText );

    /// Raw score for one feature vector (features in the model's feature order).
    double Predict( const std::vector<float>& aFeatures ) const;

    size_t TreeCount() const { return m_trees.size(); }
    size_t FeatureCount() const { return m_featureNames.size(); }
    const std::vector<std::string>& FeatureNames() const { return m_featureNames; }

private:
    struct TREE
    {
        std::vector<int>    splitFeature;
        std::vector<double> threshold;
        std::vector<int>    decisionType;
        std::vector<int>    leftChild;
        std::vector<int>    rightChild;
        std::vector<double> leafValue;
    };

    std::vector<std::string> m_featureNames;
    std::vector<TREE>        m_trees;
};

#endif // PP_BOOSTER_H
