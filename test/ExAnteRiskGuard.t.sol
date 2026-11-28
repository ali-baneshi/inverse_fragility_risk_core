// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {ExAnteRiskGuard} from "../ExAnteRiskGuard.sol";

interface Vm {
    function prank(address sender) external;
    function warp(uint256 timestamp) external;
    function expectRevert(bytes4 selector) external;
}

contract ExAnteRiskGuardTest {
    Vm private constant vm = Vm(0x7109709ECfa91a80626fF3989D68f67F5b1DD12D);

    address private constant COLD_VAULT = address(0xC01D);
    address private constant OPERATOR = address(0x0BE1);
    address private constant VENUE = address(0xFEED);
    address private constant VENUE2 = address(0xBEEF);
    bytes32 private constant ASSET = keccak256("BTC");
    bytes32 private constant ASSET2 = keccak256("ETH");

    ExAnteRiskGuard private guard;

    function setUp() public {
        guard = new ExAnteRiskGuard(
            COLD_VAULT,
            OPERATOR,
            1_000e6,
            10,
            3_000,
            300,
            300
        );
        guard.setVenueApproval(VENUE, true);
    }

    function _trade(uint256 notional, bool reduceOnly, uint256 equity, uint256 sigma, uint256 updatedAt) internal {
        vm.prank(OPERATOR);
        guard.checkAndRecordTrade(VENUE, ASSET, true, notional, reduceOnly, equity, sigma, updatedAt);
    }

    function _tradeAt(
        address venue,
        bytes32 asset,
        bool isLong,
        uint256 notional,
        bool reduceOnly,
        uint256 equity,
        uint256 sigma,
        uint256 updatedAt
    ) internal {
        vm.prank(OPERATOR);
        guard.checkAndRecordTrade(venue, asset, isLong, notional, reduceOnly, equity, sigma, updatedAt);
    }

    function testConstructorRejectsZeroVault() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidConfig.selector);
        new ExAnteRiskGuard(address(0), OPERATOR, 1_000e6, 10, 3_000, 300, 300);
    }

    function testConstructorRejectsStructAboveBps() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidConfig.selector);
        new ExAnteRiskGuard(COLD_VAULT, OPERATOR, 1_000e6, 10, 10_001, 300, 300);
    }

    function testRequestConfigUpdateRejectsZeroMinSPrice() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidConfig.selector);
        guard.requestConfigUpdate(0, 3_000, 300);
    }

    function testRequestConfigUpdateRejectsStructAboveBps() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidConfig.selector);
        guard.requestConfigUpdate(10, 10_001, 300);
    }

    function testZeroNotionalRejected() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        _trade(0, false, 10_000e6, 400, block.timestamp);
    }

    function testFutureOracleTimestampRejected() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp + 1);
    }

    function testStaleOracleRejected() public {
        vm.warp(1_000);
        vm.expectRevert(ExAnteRiskGuard.StaleOracle.selector);
        _trade(1_000e6, false, 10_000e6, 400, 1);
    }

    function testStructBulkheadRejectsOversizedTrade() public {
        vm.expectRevert(ExAnteRiskGuard.StructuralBulkheadBreached.selector);
        _trade(4_000e6, false, 10_000e6, 400, block.timestamp);
    }

    function testApprovedTradeRecordsExposure() public {
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp);
        require(guard.venueExposure(VENUE) == 1_000e6, "venue exposure not recorded");
        require(guard.totalLongDollarVol() == (1_000e6 * 400) / 10_000, "dollar vol not recorded");
    }

    function testReduceOnlyAlwaysAllowedAndFreesExposure() public {
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp);
        _trade(1_000e6, true, 10_000e6, 400, block.timestamp);
        require(guard.venueExposure(VENUE) == 0, "reduce-only did not free exposure");
        require(guard.totalLongDollarVol() == 0, "reduce-only did not free dollar vol");
    }

    function testReduceOnlyWorksAfterVenueRevocation() public {
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp);
        guard.setVenueApproval(VENUE, false);
        _trade(1_000e6, true, 10_000e6, 400, block.timestamp);
        require(guard.venueExposure(VENUE) == 0, "revoked venue trapped the exit");
    }

    function testReduceOnlyWorksDuringOracleHalt() public {
        vm.warp(1_000);
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp);
        vm.warp(10_000);
        _trade(1_000e6, true, 10_000e6, 400, 1_000);
        require(guard.totalLongDollarVol() == 0, "stale oracle trapped the exit");
    }

    function testDustDollarVolRoundsUp() public {
        _tradeAt(VENUE, ASSET, true, 1, false, 10_000e6, 1, block.timestamp);
        require(guard.totalLongDollarVol() == 1, "dust dollar-vol truncated to zero");
    }

    function testHedgedResidualRoundsUp() public {
        _tradeAt(VENUE, ASSET, true, 1_000e6, false, 10_000e6, 400, block.timestamp);
        _tradeAt(VENUE, ASSET, false, 1_000e6, false, 10_000e6, 400, block.timestamp);
        require(guard.totalLongDollarVol() == 40e6, "long dollar-vol mismatch");
        require(guard.totalShortDollarVol() == 40e6, "short dollar-vol mismatch");
    }

    function testReduceOnlyIsolatedByVenueAssetSide() public {
        guard.setVenueApproval(VENUE2, true);
        _tradeAt(VENUE, ASSET, true, 1_000e6, false, 10_000e6, 400, block.timestamp);
        _tradeAt(VENUE2, ASSET2, true, 1_000e6, false, 10_000e6, 400, block.timestamp);
        _tradeAt(VENUE, ASSET, true, 1_000e6, true, 10_000e6, 400, block.timestamp);
        require(guard.venueExposure(VENUE2) == 1_000e6, "unrelated venue exposure was wiped");
        require(guard.assetExposure(ASSET2) == 1_000e6, "unrelated asset exposure was wiped");
        require(guard.totalLongDollarVol() == 40e6, "unrelated dollar-vol was wiped");
    }

    function testVaultSweepIsTimelocked() public {
        vm.warp(100);
        uint256 floorBefore = guard.survivalFloor();
        guard.requestVaultSweep(10_000e6, 1_000e6);
        require(guard.survivalFloor() == floorBefore, "sweep changed floor immediately");
        vm.expectRevert(ExAnteRiskGuard.TimelockNotReady.selector);
        guard.executeVaultSweep();
        vm.warp(100 + 48 hours);
        guard.executeVaultSweep();
        require(guard.survivalFloor() == 900e6, "sweep did not rescale floor");
        require(guard.hasPendingVaultSweep() == false, "sweep remained pending");
    }

    function testVaultSweepRejectsZeroFloor() public {
        ExAnteRiskGuard tinyFloor = new ExAnteRiskGuard(
            COLD_VAULT,
            OPERATOR,
            1,
            10,
            3_000,
            300,
            300
        );
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        tinyFloor.requestVaultSweep(10_000e6, 9_999e6);
    }

    function testLooseningIsTimelocked() public {
        vm.warp(100);
        guard.requestConfigUpdate(5, 3_000, 300);
        require(guard.hasPendingConfig(), "loosening not queued");
        vm.expectRevert(ExAnteRiskGuard.TimelockNotReady.selector);
        guard.activatePendingConfig();
        vm.warp(100 + 48 hours);
        guard.activatePendingConfig();
        require(guard.minSPrice() == 5, "loosening not applied after timelock");
    }

    function testTighteningIsImmediate() public {
        guard.requestConfigUpdate(20, 2_000, 400);
        require(guard.minSPrice() == 20, "tightening not immediate");
        require(guard.hasPendingConfig() == false, "tightening left a pending config");
    }

    function testSetOperatorRejectsZeroAddress() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        guard.setOperator(address(0));
    }

    function testSetOperatorRotatesOperator() public {
        address next = address(0xBEEF);
        guard.setOperator(next);
        require(guard.operator() == next, "operator not rotated");
        vm.expectRevert(ExAnteRiskGuard.Unauthorized.selector);
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp);
    }

    function testOnlyOwnerCanRotateOperator() public {
        vm.prank(OPERATOR);
        vm.expectRevert(ExAnteRiskGuard.Unauthorized.selector);
        guard.setOperator(address(0xBEEF));
    }
}
